#pragma once

#include <array>
#include <cstdint>
#include <map>
#include <nlohmann/json.hpp>
#include <string>
#include <unordered_map>

namespace ledger {

inline constexpr std::int64_t minute = 60'000;
inline constexpr std::size_t max_id_bytes = 256;
inline constexpr std::size_t max_line_bytes = 65'536;

enum class Type : std::uint8_t { impression, click, conversion };
enum class Decision { accepted, duplicate, conflict };

struct Event {
    std::string campaign;
    Type type;
    std::int64_t time;
    bool operator==(const Event&) const = default;
};

struct Record {
    std::string id;
    Event event;
};

using Counts = std::array<std::uint64_t, 3>;
using Events = std::unordered_map<std::string, Event>;
using Buckets = std::unordered_map<std::string, std::map<std::int64_t, Counts>>;

Record parse_event(std::string_view line);
std::int64_t bucket_start(std::int64_t timestamp);
void validate_query(std::string_view campaign, std::int64_t start, std::int64_t end);
nlohmann::json result_json(const Counts& counts);

class State {
public:
    Decision classify(const Record& record) const;
    void apply(Record record);
    Counts query(const std::string& campaign, std::int64_t start, std::int64_t end) const;
    std::size_t bucket_count() const;

    Events events;
    Buckets buckets;
};

} // namespace ledger
