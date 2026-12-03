#include "service.hpp"

#include <cstdlib>
#include <fstream>
#include <iostream>
#include <optional>
#include <sstream>
#include <syncstream>
#include <thread>
#include <vector>

namespace ledger {

void log_event(nlohmann::json entry) {
    std::osyncstream(std::cerr) << entry.dump() << '\n';
}

std::uint64_t elapsed_us(Clock::time_point from) {
    return static_cast<std::uint64_t>(
        std::chrono::duration_cast<std::chrono::microseconds>(Clock::now() - from).count());
}

namespace {

void hold_for_test(std::string_view point) {
    const char* selected = std::getenv("CAMPAIGN_LEDGER_TEST_HOLD_POINT");
    const char* prefix = std::getenv("CAMPAIGN_LEDGER_TEST_HOLD_PATH");
    if (!selected || !prefix || point != selected) return;
    const std::string marker(prefix);
    if (std::filesystem::exists(marker + ".entered")) return;
    std::ofstream(marker + ".entered").put('\n');
    const auto deadline = Clock::now() + std::chrono::seconds(10);
    while (!std::filesystem::exists(marker + ".release")) {
        if (Clock::now() >= deadline) throw std::runtime_error("test synchronization expired");
        std::this_thread::sleep_for(std::chrono::milliseconds(2));
    }
}

struct Input {
    std::optional<Record> record;
    std::string error;
};

std::vector<Input> parse_inputs(std::string_view body) {
    std::vector<Input> rows;
    while (!body.empty()) {
        const auto newline = body.find('\n');
        auto line = body.substr(0, newline);
        if (newline == std::string_view::npos) body = {};
        else body.remove_prefix(newline + 1);
        if (rows.size() == http_line_limit) throw std::length_error("batch exceeds 1000 records");
        try {
            rows.push_back({parse_event(line), {}});
        } catch (const std::invalid_argument& issue) {
            rows.push_back({std::nullopt, issue.what()});
        }
    }
    return rows;
}

} // namespace

Service::Service(const std::filesystem::path& path, std::uint64_t wal_limit, bool serialize_reads)
    : storage_(path), limit_(wal_limit), serialize_reads_(serialize_reads),
      recovery_us_([this] {
          storage_.sync();
          return elapsed_us(opened_);
      }()), wal_bytes_(storage_.log_bytes()) {
    log_event({{"event", "recovered"}, {"wal_bytes", storage_.log_bytes()},
               {"replayed", storage_.replayed()}, {"tail_repaired_bytes", storage_.tail_bytes_removed()},
               {"recovery_us", recovery_us_}});
}

nlohmann::json Service::ingest(std::string_view body, int& status) {
    std::vector<Input> inputs;
    try {
        inputs = parse_inputs(body);
    } catch (const std::length_error& issue) {
        status = 413;
        return {{"error", issue.what()}, {"outcome", "rejected"}};
    }
    if (inputs.empty()) {
        status = 400;
        return {{"error", "empty batch"}, {"outcome", "rejected"}};
    }

    std::unique_lock writer(writer_);
    if (!healthy_) {
        status = 503;
        return {{"error", "writes unavailable"}, {"outcome", "rejected"}};
    }

    std::vector<Record> pending;
    std::unordered_map<std::string, std::size_t> positions;
    nlohmann::json results = nlohmann::json::array();
    std::uint64_t new_bytes = 0, duplicates = 0, conflicts = 0, invalid = 0;
    std::size_t line = 0;
    {
        std::shared_lock view(readers_);
        for (auto& input : inputs) {
            ++line;
            if (!input.record) {
                ++invalid;
                results.push_back({{"line", line}, {"status", "invalid"}, {"error", input.error}});
                continue;
            }

            auto& record = *input.record;
            auto decision = storage_.state.classify(record);
            if (const auto position = positions.find(record.id); position != positions.end()) {
                decision = pending[position->second].event == record.event ? Decision::duplicate : Decision::conflict;
            }
            if (decision == Decision::duplicate) {
                ++duplicates;
                results.push_back({{"line", line}, {"status", "duplicate"}});
            } else if (decision == Decision::conflict) {
                ++conflicts;
                results.push_back({{"line", line}, {"status", "conflicting"}});
            } else {
                // WAL record: length and its CRC (8), two ID lengths (4),
                // event type and timestamp (9), payload CRC (4), and ID bytes.
                new_bytes += Storage::frame_bytes(record);
                positions.emplace(record.id, pending.size());
                pending.push_back(std::move(record));
                results.push_back({{"line", line}, {"status", "accepted"}});
            }
        }
    }
    if (new_bytes != 0 && (storage_.log_bytes() >= limit_ || new_bytes > limit_ - storage_.log_bytes())) {
        status = 507;
        return {{"error", "WAL limit would be exceeded"}, {"outcome", "rejected"}};
    }

    try {
        for (const auto& record : pending) storage_.append(record);
        fault_point("before-log-sync");
        hold_for_test("before-sync");
        const auto begin = Clock::now();
        storage_.sync();
        sync_us_ += elapsed_us(begin);
        ++sync_count_;
        fault_point("after-log-sync");
        {
            // Keep the previous view readable during disk I/O. Publish the batch
            // under one exclusive guard, after the WAL durability boundary.
            std::unique_lock view(readers_);
            try {
                for (auto& record : pending) storage_.state.apply(std::move(record));
            } catch (...) {
                healthy_ = false;
                throw;
            }
        }
    } catch (const std::exception& error) {
        // A failed apply may have modified a subset of the in-memory state.
        // Fail all data requests until restart rebuilds the view from the WAL.
        healthy_ = false;
        log_event({{"event", "storage_failure"}, {"operation", "ingest"}, {"error", error.what()}});
        status = 503;
        return {{"error", "storage failure; restart before retrying"}, {"outcome", "uncertain"}};
    }

    wal_bytes_ = storage_.log_bytes();
    accepted_ += pending.size();
    duplicate_ += duplicates;
    conflicts_ += conflicts;
    invalid_ += invalid;
    status = 200;
    return {{"outcome", "committed"}, {"accepted", pending.size()}, {"duplicate", duplicates},
            {"conflicting", conflicts}, {"invalid", invalid}, {"records", std::move(results)}};
}

nlohmann::json Service::query(const std::string& campaign, std::int64_t start, std::int64_t end) const {
    const auto begin = Clock::now();
    std::unique_lock serial(writer_, std::defer_lock);
    if (serialize_reads_) serial.lock();
    std::shared_lock view(readers_);
    query_wait_us_ += elapsed_us(begin);
    if (!healthy_) throw std::runtime_error("committed view unavailable");
    return result_json(storage_.state.query(campaign, start, end));
}

std::string Service::metrics() const {
    std::ostringstream out;
    out << "campaign_ledger_ingested_total{outcome=\"accepted\"} " << accepted_ << '\n'
        << "campaign_ledger_ingested_total{outcome=\"duplicate\"} " << duplicate_ << '\n'
        << "campaign_ledger_ingested_total{outcome=\"conflicting\"} " << conflicts_ << '\n'
        << "campaign_ledger_ingested_total{outcome=\"invalid\"} " << invalid_ << '\n'
        << "campaign_ledger_wal_bytes " << wal_bytes_ << '\n'
        << "campaign_ledger_recovery_microseconds " << recovery_us_ << '\n'
        << "campaign_ledger_wal_sync_microseconds_total " << sync_us_ << '\n'
        << "campaign_ledger_wal_sync_total " << sync_count_ << '\n'
        << "campaign_ledger_query_lock_wait_microseconds_total " << query_wait_us_ << '\n'
        << "campaign_ledger_checkpoints_total " << checkpoints_ << '\n';
    return out.str();
}

void Service::checkpoint() {
    const auto start = Clock::now();
    std::unique_lock writer(writer_);
    if (!healthy_) return;
    try {
        // The writer guard serializes checkpointing with mutation. Query threads
        // only read the same state and can continue throughout checkpoint I/O.
        hold_for_test("checkpoint");
        storage_.checkpoint();
        ++checkpoints_;
        log_event({{"event", "checkpoint"}, {"duration_us", elapsed_us(start)}});
    } catch (const std::exception& error) {
        healthy_ = false;
        log_event({{"event", "storage_failure"}, {"operation", "checkpoint"}, {"error", error.what()}});
    }
}

} // namespace ledger
