#pragma once

#include "storage.hpp"

#include <atomic>
#include <chrono>
#include <mutex>
#include <shared_mutex>

namespace ledger {

using Clock = std::chrono::steady_clock;
constexpr std::size_t http_body_limit = 1U << 20;
constexpr std::size_t http_line_limit = 1000;

void log_event(nlohmann::json entry);
std::uint64_t elapsed_us(Clock::time_point from);

class Service {
public:
    Service(const std::filesystem::path& path, std::uint64_t wal_limit, bool serialize_reads);
    nlohmann::json ingest(std::string_view body, int& status);
    nlohmann::json query(const std::string& campaign, std::int64_t start, std::int64_t end) const;
    std::string metrics() const;
    void checkpoint();

    bool ready() const { return healthy_.load() && wal_bytes_.load() < limit_; }

private:
    mutable std::mutex writer_;
    mutable std::shared_mutex readers_;
    const Clock::time_point opened_{Clock::now()};
    Storage storage_;
    std::atomic_bool healthy_{true};
    const std::uint64_t limit_;
    const bool serialize_reads_;
    const std::uint64_t recovery_us_;
    std::atomic_uint64_t wal_bytes_;
    std::atomic_uint64_t accepted_{0};
    std::atomic_uint64_t duplicate_{0};
    std::atomic_uint64_t conflicts_{0};
    std::atomic_uint64_t invalid_{0};
    std::atomic_uint64_t sync_us_{0};
    std::atomic_uint64_t sync_count_{0};
    mutable std::atomic_uint64_t query_wait_us_{0};
    std::atomic_uint64_t checkpoints_{0};
};

} // namespace ledger
