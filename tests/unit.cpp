#include "engine.hpp"

#include <iostream>
#include <stdexcept>

namespace {
void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}
}

int main() {
    using namespace ledger;
    try {
        require(bucket_start(-1) == -minute, "negative minute floor");
        require(bucket_start(-minute) == -minute, "exact negative minute");
        require(bucket_start(minute - 1) == 0, "last millisecond in minute");
        require(bucket_start(minute) == minute, "new minute");
        auto record = parse_event(R"({"event_id":"x","campaign_id":"é","event_type":"click","event_time_ms":-1})");
        State state;
        require(state.classify(record) == Decision::accepted, "first event accepted");
        state.apply(record);
        require(state.classify(record) == Decision::duplicate, "equal event duplicate");
        record.event.time = 0;
        require(state.classify(record) == Decision::conflict, "different timestamp conflict");
        require(state.query("é", -minute, 0) == Counts{0, 1, 0}, "correct half-open counts");
        require(state.query("é", 0, minute) == Counts{}, "endpoint excluded");
        require(result_json({0, 1, 0})["ctr"].is_null(), "zero denominator");
        require(result_json({8, 2, 1})["ctr"] == 0.25, "ratio of totals");
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
