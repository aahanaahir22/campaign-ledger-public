# Search headline experiment readout

**Evidence:** Deterministic simulation of a fictional hotel campaign. No customer records, platform exports, live spend, or production outcomes.

**Question:** Would a flexibility-led headline increase confirmed bookings compared with a price-led headline? The simulation changes one headline and holds eligibility, targeting, the offer, landing page, and bidding constant. Assignment is at the eligible user level. The fixed enrollment window is October 5–November 1, 2026 UTC. The final snapshot is November 23, 2026 UTC.

| Scenario | Control / treatment assigned | Confirmed booker rate | Absolute lift and 95% CI | Decision |
| --- | ---: | ---: | --- | --- |
| Rollout | 24,025 / 23,975 | 4.20% → 6.21% | +2.02 pp [1.62, 2.42] | Stage a rollout |
| Higher CTR | 24,025 / 23,975 | 4.20% → 4.56% | +0.36 pp [−0.0028, 0.73] | Keep the current headline |
| Uneven assignment | 20,175 / 27,825 | 4.20% → 6.19% | Readout blocked by balance check | Investigate assignment |

**Rollout.** Treatment produced 1,490 unique confirmed bookers versus 1,008 in control. The estimated booking-rate lift was 48.13% relative. Attributed media CPA moved from $4.72 to $4.07. The cancellation rate moved from 11.06% to 11.54%, within the illustrative +3 pp guardrail. Monitor acquisition cost and cancellations during a staged rollout.

**Higher CTR.** CTR rose from 13.30% to 17.16%. Confirmed booking lift was uncertain and below the planned +0.8 pp threshold, while attributed CPA moved from $4.72 to $5.55. Review post-click conversion before proposing a new test.

**Uneven assignment.** Treatment received 57.97% of eligible users against a planned 50%. Investigate assignment, enrollment and logging before interpreting performance.

**Interim snapshot.** On November 15, only 36,089 of the 48,000 rollout-scenario users had completed follow-up. The decision stayed open even though the preliminary interval favored treatment. The final readout uses the full planned enrollment window and waits for 7 days of booking follow-up plus up to 14 days for cancellations.

The scenarios demonstrate how the decision rules respond to known inputs. The estimates describe the generated records.
