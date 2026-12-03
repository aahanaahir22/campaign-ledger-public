#include "storage.hpp"

#include <array>
#include <charconv>
#include <chrono>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string_view>

namespace {
using nlohmann::json;
using Clock = std::chrono::steady_clock;

constexpr std::string_view usage = R"(Usage:
  campaign-ledger --dir DIR ingest [FILE|-] [--batch-size N]
  campaign-ledger --dir DIR query CAMPAIGN START_MS END_MS
  campaign-ledger --dir DIR query-many FILE [--timings]
  campaign-ledger --dir DIR checkpoint
  campaign-ledger --dir DIR stats
)";

void report_benchmark_memory() {
    if (std::getenv("CAMPAIGN_LEDGER_REPORT_RSS") == nullptr) return;
    std::ifstream process("/proc/self/status");
    std::string key;
    while (process >> key) {
        if (key == "VmHWM:") {
            std::uint64_t kib = 0;
            if (process >> kib) {
                std::cerr << "peak_rss_kib=" << kib << '\n';
                return;
            }
            break;
        }
        process.ignore(std::numeric_limits<std::streamsize>::max(), '\n');
    }
    throw std::runtime_error("cannot read process VmHWM");
}

std::int64_t integer(std::string_view text) {
    std::int64_t value{};
    const auto [end, error] = std::from_chars(text.data(), text.data() + text.size(), value);
    if (error != std::errc{} || end != text.data() + text.size()) {
        throw std::invalid_argument("expected a signed integer in range");
    }
    return value;
}

// The extra two bytes allow a full-length line plus a delimiter and terminator.
bool read_line(std::istream& input, std::string& line) {
    std::array<char, ledger::max_line_bytes + 2> buffer;
    input.getline(buffer.data(), static_cast<std::streamsize>(buffer.size()));
    const auto count = static_cast<std::size_t>(input.gcount());
    if (input.bad()) throw std::runtime_error("input read failed");
    if (input.eof() && count == 0) return false;
    if (input.fail() && !input.eof()) {
        input.clear();
        input.ignore(std::numeric_limits<std::streamsize>::max(), '\n');
        if (input.bad()) throw std::runtime_error("input read failed while discarding long line");
        line.assign(buffer.data(), count);
    } else {
        line.assign(buffer.data(), count - (input.eof() ? 0U : 1U));
    }
    return true;
}

template <typename Handle>
void for_lines(const std::string& filename, Handle handle) {
    std::ifstream file;
    if (filename != "-") {
        file.open(filename, std::ios::binary);
        if (!file) throw std::runtime_error("cannot open input " + filename);
    }
    std::istream& input = filename == "-" ? std::cin : file;
    std::string line;
    std::uint64_t number = 0;
    while (read_line(input, line)) handle(line, ++number);
}

void ingest(ledger::Storage& storage, const std::string& filename, std::uint64_t batch_size) {
    std::uint64_t accepted = 0;
    std::uint64_t duplicates = 0;
    std::uint64_t conflicts = 0;
    std::uint64_t invalid = 0;
    const auto persist = [&] {
        ledger::fault_point("before-log-sync");
        storage.sync();
        ledger::fault_point("after-log-sync");
    };
    for_lines(filename, [&](const std::string& line, std::uint64_t number) {
        ledger::Record record;
        try {
            record = ledger::parse_event(line);
        } catch (const std::invalid_argument& error) {
            ++invalid;
            std::cerr << "line " << number << ": invalid: " << error.what() << '\n';
            return;
        }
        switch (storage.state.classify(record)) {
            case ledger::Decision::duplicate:
                ++duplicates;
                return;
            case ledger::Decision::conflict:
                ++conflicts;
                std::cerr << "line " << number << ": conflict: event_id already has different data\n";
                return;
            case ledger::Decision::accepted:
                storage.append(record);
                storage.state.apply(std::move(record));
                if (++accepted % batch_size == 0) persist();
        }
    });
    // Recovered records can be visible in Linux's cache without having been synced.
    // A duplicate-only retry therefore has the same durability boundary as a write.
    if (accepted == 0 || accepted % batch_size != 0) persist();
    std::cout << json{{"accepted", accepted}, {"duplicate", duplicates}, {"conflicting", conflicts},
                      {"invalid", invalid}}.dump() << '\n';
}

void query_many(const ledger::State& state, const std::string& filename, bool timings) {
    for_lines(filename, [&](const std::string& line, std::uint64_t number) {
        if (line.size() > ledger::max_line_bytes || line.find('\0') != std::string::npos) {
            throw std::invalid_argument("invalid query line " + std::to_string(number));
        }
        const auto request = json::parse(line, [](int depth, auto type, auto&) {
            if (type == json::parse_event_t::object_start ||
                (type == json::parse_event_t::array_start && depth > 0)) {
                throw std::invalid_argument("nested values are outside the query schema");
            }
            return true;
        }, false);
        if (!request.is_array() || request.size() != 3 ||
            !request[0].is_string() || !request[1].is_number_integer() || !request[2].is_number_integer()) {
            throw std::invalid_argument("query line " + std::to_string(number) + ": expected [campaign,start_ms,end_ms]");
        }
        const auto campaign = request[0].get<std::string>();
        const auto start = integer(request[1].dump());
        const auto end = integer(request[2].dump());
        const auto before = Clock::now();
        const auto counts = state.query(campaign, start, end);
        const auto elapsed = std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - before).count();
        auto response = ledger::result_json(counts);
        if (timings) response["query_ns"] = elapsed;
        std::cout << response.dump() << '\n';
    });
}

} // namespace

int main(int argc, char** argv) {
    try {
        if (argc == 2 && std::string_view(argv[1]) == "--help") {
            std::cout << usage;
            return 0;
        }
        if (argc < 4 || std::string_view(argv[1]) != "--dir" || std::string_view(argv[2]).empty()) {
            throw std::invalid_argument(std::string(usage));
        }
        const std::string_view command = argv[3];
        if (command == "ingest") {
            int arg = 4;
            std::string filename = "-";
            if (arg < argc && std::string_view(argv[arg]) != "--batch-size") filename = argv[arg++];
            std::int64_t size = 1000;
            if (argc - arg == 2 && std::string_view(argv[arg]) == "--batch-size") {
                size = integer(argv[arg + 1]);
                arg += 2;
            }
            if (arg != argc || size <= 0) throw std::invalid_argument("ingest requires optional FILE and positive --batch-size");
            ledger::Storage storage(argv[2]);
            ingest(storage, filename, static_cast<std::uint64_t>(size));
        } else if (command == "query" && argc == 7) {
            const auto start = integer(argv[5]);
            const auto end = integer(argv[6]);
            ledger::validate_query(argv[4], start, end);
            const ledger::Storage storage(argv[2]);
            std::cout << ledger::result_json(storage.state.query(argv[4], start, end)).dump() << '\n';
        } else if (command == "query-many" && (argc == 5 || (argc == 6 && std::string_view(argv[5]) == "--timings"))) {
            const ledger::Storage storage(argv[2]);
            query_many(storage.state, argv[4], argc == 6);
        } else if (command == "checkpoint" && argc == 4) {
            ledger::Storage storage(argv[2]);
            storage.checkpoint();
            std::cout << json{{"checkpointed", storage.state.events.size()}, {"log_bytes", storage.log_bytes()}}.dump() << '\n';
        } else if (command == "stats" && argc == 4) {
            const ledger::Storage storage(argv[2]);
            std::cout << json{{"unique_events", storage.state.events.size()}, {"campaigns", storage.state.buckets.size()},
                              {"buckets", storage.state.bucket_count()}, {"log_bytes", storage.log_bytes()},
                              {"replayed_events", storage.replayed()}, {"tail_bytes_removed", storage.tail_bytes_removed()}}.dump() << '\n';
        } else {
            throw std::invalid_argument(std::string(usage));
        }
        std::cout.flush();
        report_benchmark_memory();
        return std::cout ? 0 : 1;
    } catch (const std::exception& error) {
        std::cerr << "campaign-ledger: " << error.what() << '\n';
        return 1;
    }
}
