#include "service.hpp"

#include <array>
#include <charconv>
#include <csignal>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <limits>
#include <pthread.h>
#include <sstream>
#include <string_view>
#include <thread>

#include <httplib.h>

namespace {
using nlohmann::json;
using ledger::Clock;

struct Config {
    std::string directory;
    std::string bind = "127.0.0.1";
    unsigned port = 8080;
    unsigned threads = 8;
    unsigned pending = 4;
    std::uint64_t wal_max = 256ULL << 20;
    bool behind_tls = false;
    bool serialize_reads = false;
};

template <class Integer>
Integer integer(std::string_view input, std::string_view name) {
    Integer value{};
    const auto [end, code] = std::from_chars(input.data(), input.data() + input.size(), value);
    if (code != std::errc() || end != input.data() + input.size()) {
        throw std::invalid_argument("invalid integer for " + std::string(name));
    }
    return value;
}

Config config_from(int argc, char** argv) {
    Config config;
    for (int i = 1; i < argc; ++i) {
        const std::string_view option = argv[i];
        if (option == "--behind-tls") config.behind_tls = true;
        else if (option == "--serialize-reads") config.serialize_reads = true;
        else {
            if (++i == argc) throw std::invalid_argument("missing value for " + std::string(option));
            const std::string_view value = argv[i];
            if (option == "--dir") config.directory = value;
            else if (option == "--bind") config.bind = value;
            else if (option == "--port") config.port = integer<unsigned>(value, option);
            else if (option == "--threads") config.threads = integer<unsigned>(value, option);
            else if (option == "--pending-writes") config.pending = integer<unsigned>(value, option);
            else if (option == "--wal-max-bytes") config.wal_max = integer<std::uint64_t>(value, option);
            else throw std::invalid_argument("unknown option " + std::string(option));
        }
    }
    if (config.directory.empty() || config.port > 65535 || config.threads < 3 || config.threads > 64 ||
        config.pending == 0 || config.pending > config.threads - 2 || config.wal_max < 24) {
        throw std::invalid_argument("required --dir; use port 0–65535, threads 3–64, pending writes 1–(threads-2), WAL limit >=24");
    }
    return config;
}

void send(httplib::Response& response, int status, const json& content) {
    response.status = status;
    response.set_content(content.dump(), "application/json");
}

bool token_matches(std::string_view provided, std::string_view expected) {
    if (provided.size() != expected.size()) return false;
    unsigned difference = 0;
    for (std::size_t i = 0; i < provided.size(); ++i) {
        difference |= static_cast<unsigned char>(provided[i]) ^ static_cast<unsigned char>(expected[i]);
    }
    return difference == 0;
}

class Admission {
public:
    Admission(std::atomic_uint& active, unsigned maximum) : active_(active) {
        auto count = active_.load();
        while (count < maximum) {
            if (active_.compare_exchange_weak(count, count + 1)) {
                accepted_ = true;
                break;
            }
        }
    }
    ~Admission() { if (accepted_) --active_; }
    bool granted() const { return accepted_; }
    Admission(const Admission&) = delete;
    Admission& operator=(const Admission&) = delete;

private:
    std::atomic_uint& active_;
    bool accepted_ = false;
};

struct Latency {
    static constexpr std::array<std::uint64_t, 6> bounds{500, 1000, 5000, 20000, 100000, 1000000};
    std::array<std::atomic_uint64_t, bounds.size()> buckets{};
    std::atomic_uint64_t sum{};
    std::atomic_uint64_t count{};

    void observe(std::uint64_t us) {
        for (std::size_t i = 0; i < bounds.size(); ++i) {
            if (us <= bounds[i]) ++buckets[i];
        }
        sum += us;
        ++count;
    }

    void write(std::ostream& out, std::string_view route) const {
        const std::string labels = "{route=\"" + std::string(route) + "\"";
        constexpr std::string_view name = "campaign_ledger_http_request_microseconds";
        for (std::size_t i = 0; i < bounds.size(); ++i) {
            out << name << "_bucket" << labels << ",le=\"" << bounds[i] << "\"} " << buckets[i] << '\n';
        }
        out << name << "_bucket" << labels << ",le=\"+Inf\"} " << count << '\n'
            << name << "_sum" << labels << "} " << sum << '\n'
            << name << "_count" << labels << "} " << count << '\n';
    }
};

void report(std::string_view route, int status, Clock::time_point started, Latency& latency) {
    const auto time = ledger::elapsed_us(started);
    latency.observe(time);
    ledger::log_event({{"event", "http_request"}, {"route", route}, {"status", status}, {"duration_us", time}});
}

std::uint64_t peak_rss_kib() {
    std::ifstream input("/proc/self/status");
    std::string key;
    while (input >> key) {
        if (key == "VmHWM:") {
            std::uint64_t result{};
            input >> result;
            return result;
        }
        input.ignore(std::numeric_limits<std::streamsize>::max(), '\n');
    }
    return 0;
}

int serve(const Config& config) {
    const char* configured = std::getenv("CAMPAIGN_LEDGER_WRITE_TOKEN");
    const std::string expected = configured ? std::string("Bearer ") + configured : "";
    const bool loopback = config.bind == "127.0.0.1" || config.bind == "::1";
    if ((configured && std::string_view(configured).size() < 16) ||
        (!loopback && (!config.behind_tls || expected.empty()))) {
        throw std::invalid_argument("token must have at least 16 characters; non-loopback also requires --behind-tls");
    }

    sigset_t signals;
    sigemptyset(&signals);
    sigaddset(&signals, SIGINT);
    sigaddset(&signals, SIGTERM);
    sigaddset(&signals, SIGUSR1);
    if (pthread_sigmask(SIG_BLOCK, &signals, nullptr) != 0) throw std::runtime_error("block process signals");

    ledger::Service service(config.directory, config.wal_max, config.serialize_reads);
    std::atomic_uint pending{0};
    std::atomic_uint64_t overloaded{0};
    std::atomic_uint64_t rejected{0};
    std::atomic_bool stopping{false};
    Latency ingest_latency, query_latency;
    httplib::Server server;
    server.new_task_queue = [&config] { return new httplib::ThreadPool(config.threads, config.threads, config.threads * 2); };
    server.set_payload_max_length(ledger::http_body_limit)
        .set_keep_alive_max_count(1).set_read_timeout(5).set_write_timeout(5);
    server.set_error_handler([&](const httplib::Request&, httplib::Response& response) {
        if (!response.body.empty()) return;
        ++rejected;
        if (response.status < 500) {
            send(response, response.status, {{"error", "request rejected"}, {"outcome", "rejected"}});
        } else {
            send(response, response.status, {{"error", "request failed"}, {"outcome", "uncertain"}});
        }
        ledger::log_event({{"event", "http_rejected"}, {"status", response.status}});
    });
    server.Post("/v1/events", [&](const httplib::Request& request, httplib::Response& response) {
        const auto started = Clock::now();
        if (!expected.empty() &&
            (request.get_header_value_count("Authorization") != 1 ||
             !token_matches(request.get_header_value("Authorization"), expected))) {
            response.set_header("WWW-Authenticate", "Bearer");
            send(response, 401, {{"error", "write authorization required"}, {"outcome", "rejected"}});
        } else {
            Admission admission(pending, config.pending);
            if (!admission.granted()) {
                ++overloaded;
                response.set_header("Retry-After", "1");
                send(response, 429, {{"error", "write queue is full"}, {"outcome", "rejected"}});
            } else {
                int status = 500;
                const auto result = service.ingest(request.body, status);
                send(response, status, result);
            }
        }
        report("ingest", response.status, started, ingest_latency);
    });
    server.Get(R"(/v1/campaigns/([\s\S]+)/metrics)", [&](const httplib::Request& request, httplib::Response& response) {
        const auto started = Clock::now();
        try {
            if (request.get_param_value_count("start_ms") != 1 || request.get_param_value_count("end_ms") != 1) {
                throw std::invalid_argument("exactly one start_ms and end_ms are required");
            }
            const auto start = integer<std::int64_t>(request.get_param_value("start_ms"), "start_ms");
            const auto end = integer<std::int64_t>(request.get_param_value("end_ms"), "end_ms");
            send(response, 200, service.query(request.matches[1].str(), start, end));
        } catch (const std::invalid_argument& error) {
            send(response, 400, {{"error", error.what()}});
        } catch (const std::runtime_error&) {
            send(response, 503, {{"error", "committed view unavailable"}});
        }
        report("query", response.status, started, query_latency);
    });
    server.Get("/health/live", [](const httplib::Request&, httplib::Response& response) {
        send(response, 200, {{"status", "live"}});
    });
    server.Get("/health/ready", [&](const httplib::Request&, httplib::Response& response) {
        const bool ready = !stopping && service.ready();
        send(response, ready ? 200 : 503, {{"status", ready ? "ready" : "not-ready"}});
    });
    server.Get("/metrics", [&](const httplib::Request&, httplib::Response& response) {
        std::ostringstream out;
        out << service.metrics()
            << "campaign_ledger_pending_writes " << pending << '\n'
            << "campaign_ledger_overload_rejections_total " << overloaded << '\n'
            << "campaign_ledger_parser_rejections_total " << rejected << '\n'
            << "campaign_ledger_peak_rss_kib " << peak_rss_kib() << '\n'
            << "# TYPE campaign_ledger_http_request_microseconds histogram\n";
        ingest_latency.write(out, "ingest");
        query_latency.write(out, "query");
        response.set_content(out.str(), "text/plain; version=0.0.4; charset=utf-8");
    });

    int port = static_cast<int>(config.port);
    if (port == 0) port = server.bind_to_any_port(config.bind);
    else if (!server.bind_to_port(config.bind, port)) port = -1;
    if (port < 0) throw std::runtime_error("bind HTTP listener");
    std::thread supervisor([&] {
        int event = 0;
        while (sigwait(&signals, &event) == 0 && event == SIGUSR1) service.checkpoint();
        stopping = true;
        server.stop();
    });
    std::cout << json{{"event", "listening"}, {"port", port}}.dump() << std::endl;
    const bool ok = server.listen_after_bind();
    const bool interrupted = stopping.load();
    if (!interrupted) (void)pthread_kill(supervisor.native_handle(), SIGTERM);
    supervisor.join();
    ledger::log_event({{"event", "shutdown"}, {"listener_ok", ok}});
    return ok || interrupted ? 0 : 1;
}
} // namespace

int main(int argc, char** argv) {
    if (argc == 2 && std::string_view(argv[1]) == "--help") {
        std::cout << "campaign-ledger-http --dir DIR [--bind IP] [--port N] [--threads N] "
                     "[--pending-writes N] [--wal-max-bytes N] [--behind-tls] [--serialize-reads]\n";
        return 0;
    }
    try {
        return serve(config_from(argc, argv));
    } catch (const std::exception& error) {
        ledger::log_event({{"event", "startup_failure"}, {"error", error.what()}});
        return 1;
    }
}
