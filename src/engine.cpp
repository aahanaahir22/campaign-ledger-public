#include "engine.hpp"

#include <limits>
#include <stdexcept>
#include <string_view>
#include <utility>
#include <unordered_set>

namespace ledger {
namespace {

// Reserving one minute at each end keeps flooring and aligned bounds representable.
constexpr auto min_time = std::numeric_limits<std::int64_t>::min() + minute;
constexpr auto max_time = std::numeric_limits<std::int64_t>::max() - minute;

bool valid_id(std::string_view value) {
    return !value.empty() && value.size() <= max_id_bytes;
}

Type event_type(const nlohmann::json& value) {
    if (value == "impression") return Type::impression;
    if (value == "click") return Type::click;
    if (value == "conversion") return Type::conversion;
    throw std::invalid_argument("event_type must be impression, click, or conversion");
}

} // namespace

Record parse_event(std::string_view line) {
    if (line.size() > max_line_bytes) throw std::invalid_argument("line exceeds 65536 bytes");
    if (line.find('\0') != std::string_view::npos || line.starts_with("\xef\xbb\xbf")) {
        throw std::invalid_argument("record contains a raw NUL or UTF-8 BOM");
    }
    std::unordered_set<std::string> keys;
    bool duplicate_key = false;
    auto value = nlohmann::json::parse(line, [&](int depth, auto type, auto& parsed) {
        if (depth == 1 && type == nlohmann::json::parse_event_t::key) {
            if (!keys.insert(parsed.template get<std::string>()).second) duplicate_key = true;
        }
        if (type == nlohmann::json::parse_event_t::object_start && depth > 0) {
            throw std::invalid_argument("nested objects are outside the event schema");
        }
        if (type == nlohmann::json::parse_event_t::array_start) {
            throw std::invalid_argument("arrays are outside the event schema");
        }
        return true;
    }, false);
    if (duplicate_key) throw std::invalid_argument("duplicate JSON field");
    if (!value.is_object() || value.size() != 4 || !value.contains("event_id") ||
        !value.contains("campaign_id") || !value.contains("event_type") || !value.contains("event_time_ms")) {
        throw std::invalid_argument("expected a JSON object with exactly the four event fields");
    }
    if (!value["event_id"].is_string() || !value["campaign_id"].is_string()) {
        throw std::invalid_argument("event_id and campaign_id must be strings");
    }
    auto id = value["event_id"].get<std::string>();
    auto campaign = value["campaign_id"].get<std::string>();
    if (!valid_id(id) || !valid_id(campaign)) throw std::invalid_argument("IDs must contain 1 to 256 UTF-8 bytes");
    const auto& timestamp = value["event_time_ms"];
    if (!timestamp.is_number_integer() ||
        (timestamp.is_number_unsigned() && timestamp.get<std::uint64_t>() > static_cast<std::uint64_t>(max_time))) {
        throw std::invalid_argument("event_time_ms must be an in-range integer");
    }
    const auto time = timestamp.get<std::int64_t>();
    (void)bucket_start(time);
    return {std::move(id), {std::move(campaign), event_type(value["event_type"]), time}};
}

std::int64_t bucket_start(std::int64_t timestamp) {
    if (timestamp < min_time || timestamp > max_time) throw std::invalid_argument("event_time_ms is out of range");
    const auto remainder = timestamp % minute;
    return timestamp - remainder - (remainder < 0 ? minute : 0);
}

void validate_query(std::string_view campaign, std::int64_t start, std::int64_t end) {
    if (!valid_id(campaign)) throw std::invalid_argument("campaign must contain 1 to 256 UTF-8 bytes");
    if (start >= end || start % minute != 0 || end % minute != 0) {
        throw std::invalid_argument("query requires minute-aligned integer bounds with start < end");
    }
}

nlohmann::json result_json(const Counts& counts) {
    return {{"impressions", counts[0]}, {"clicks", counts[1]}, {"conversions", counts[2]},
            {"ctr", counts[0] ? nlohmann::json(static_cast<double>(counts[1]) / static_cast<double>(counts[0]))
                              : nlohmann::json(nullptr)}};
}

Decision State::classify(const Record& record) const {
    const auto found = events.find(record.id);
    if (found == events.end()) return Decision::accepted;
    return found->second == record.event ? Decision::duplicate : Decision::conflict;
}

void State::apply(Record record) {
    const auto [entry, inserted] = events.emplace(std::move(record.id), std::move(record.event));
    if (!inserted) throw std::logic_error("duplicate accepted event in durable storage");
    const auto& event = entry->second;
    ++buckets[event.campaign][bucket_start(event.time)][static_cast<std::size_t>(event.type)];
}

Counts State::query(const std::string& campaign, std::int64_t start, std::int64_t end) const {
    validate_query(campaign, start, end);
    Counts result{};
    const auto found = buckets.find(campaign);
    if (found == buckets.end()) return result;
    const auto& times = found->second;
    const auto add = [&](const Counts& counts) {
        for (std::size_t index = 0; index < result.size(); ++index) result[index] += counts[index];
    };
#ifdef LEDGER_SCAN_BASELINE
    for (const auto& [time, counts] : times) {
        if (start <= time && time < end) add(counts);
    }
#else
    for (auto current = times.lower_bound(start); current != times.end() && current->first < end; ++current) {
        add(current->second);
    }
#endif
    return result;
}

std::size_t State::bucket_count() const {
    std::size_t result = 0;
    for (const auto& [campaign, times] : buckets) result += times.size();
    return result;
}

} // namespace ledger
