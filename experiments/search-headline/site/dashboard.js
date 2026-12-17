"use strict";

const pct = value => value == null ? "—" : (100 * value).toFixed(2) + "%";
const pp = value => {
    if (value == null) return "—";
    const points = 100 * value;
    const decimals = points !== 0 && Math.abs(points) < 0.01 ? 4 : 2;
    return (points >= 0 ? "+" : "") + points.toFixed(decimals) + " pp";
};
const integer = value => value.toLocaleString("en-US");
const rate = (x, y) => y ? x / y : null;
const money = (cents, currency) => cents == null ? "—" : new Intl.NumberFormat("en-US", {
    style: "currency", currency
}).format(cents / 100);
const cutoffDay = brief => {
    const cutoff = new Date(brief.as_of + "T00:00:00Z");
    cutoff.setUTCDate(cutoff.getUTCDate() - brief.booking_days - brief.cancellation_days);
    return cutoff.toISOString().slice(0, 10);
};

function wilson(count, n) {
    const z = 1.959963984540054;
    const p = count / n;
    const center = p + z ** 2 / (2 * n);
    const radius = z * Math.sqrt(p * (1 - p) / n + z ** 2 / (4 * n ** 2));
    const denominator = 1 + z ** 2 / n;
    return [(center - radius) / denominator, (center + radius) / denominator];
}

function filtered(table, filters) {
    return table.rows.filter(([day, , market, device]) => day >= filters.start && day <= filters.end
        && (!filters.market || market === filters.market) && (!filters.device || device === filters.device));
}

function summarize(cohorts, media, arm, cutoff) {
    const total = {assigned: 0, mature: 0, bookers: 0, bookings: 0, cancellations: 0,
        impressions: 0, clicks: 0, spend: 0, completeSpend: true, matureSpend: 0,
        completeMatureSpend: true, mediaRows: 0, confirmed: 0};
    for (const [, tag, , , assigned, mature, bookers, bookings, cancellations] of cohorts) {
        if (tag !== arm) continue;
        total.assigned += assigned;
        total.mature += mature;
        total.bookers += bookers;
        total.bookings += bookings;
        total.cancellations += cancellations;
    }
    for (const [day, tag, , , impressions, clicks, spend, confirmed] of media) {
        if (tag !== arm) continue;
        total.mediaRows++;
        total.impressions += impressions;
        total.clicks += clicks;
        total.spend += spend ?? 0;
        total.completeSpend &&= spend != null;
        if (day <= cutoff) {
            total.matureSpend += spend ?? 0;
            total.completeMatureSpend &&= spend != null;
            total.confirmed += confirmed;
        }
    }
    return total;
}

const byId = id => document.getElementById(id);
const show = (id, value) => { byId(id).textContent = value; };
const memos = {
    "Rollout candidate": "Booking lift cleared the planned threshold and the cancellation guardrail. Consider a staged rollout and monitor cost per booking.",
    "Inconclusive": "The experiment did not clear the booking-lift rule. Review CTR as a diagnostic and keep the current headline.",
    "Investigate assignment imbalance": "The split diverged from the planned allocation. Check eligibility rules, logging, and assignment before interpreting lift.",
    "Review cancellation guardrail": "Resolve the cancellation guardrail before scaling the treatment.",
    "Keep control": "The observed booking-rate interval favors the control. Retain the current headline.",
    "Continue collecting data": "The planned readout requires the full enrollment window, enough users in each arm, and time for bookings and cancellations to mature.",
    "Exploratory slice": "Market, device, and partial date views are descriptive. Use the full randomized population for the rollout decision."
};

function download(name, table, rows) {
    const cell = value => value == null ? "" : '"' + String(value).replaceAll('"', '""') + '"';
    const content = [table.columns, ...rows].map(row => row.map(cell).join(",")).join("\r\n") + "\r\n";
    const url = URL.createObjectURL(new Blob([content], {type: "text/csv;charset=utf-8"}));
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = name;
    anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function render(reports) {
    const snapshot = byId("snapshot").value;
    const scenario = byId("scenario").value;
    const {brief, scenarios} = reports[snapshot];
    const report = scenarios[scenario];
    const filters = Object.fromEntries(["start", "end", "market", "device"].map(key => [key, byId(key).value]));
    const error = !filters.start || !filters.end || filters.start > filters.end ||
        filters.start < brief.start || filters.end > brief.end;
    show("error", error ? "Choose a start and end date within the enrollment window." : "");
    for (const item of document.querySelectorAll("main > section, .cards")) item.hidden = error;
    if (error) return;
    const isFull = filters.start === brief.start && filters.end === brief.end && !filters.market && !filters.device;
    const cutoff = cutoffDay(brief);
    const cohorts = filtered(report.cohort_daily, filters);
    const media = filtered(report.media_daily, filters);
    const control = summarize(cohorts, media, "Control", cutoff);
    const treatment = summarize(cohorts, media, "Treatment", cutoff);
    const p0 = rate(control.bookers, control.mature);
    const p1 = rate(treatment.bookers, treatment.mature);
    const delta = p0 != null && p1 != null ? p1 - p0 : null;
    const verdict = isFull ? report.summary.decision : "Exploratory slice";
    let interval = report.summary.interval;
    if (!isFull) {
        interval = null;
        if (delta != null) {
            const [low0, high0] = wilson(control.bookers, control.mature);
            const [low1, high1] = wilson(treatment.bookers, treatment.mature);
            interval = [delta - Math.hypot(p1 - low1, high0 - p0), delta + Math.hypot(high1 - p1, p0 - low0)];
        }
    }
    document.querySelector(".decision").dataset.verdict = verdict;
    show("source", brief.provenance);
    show("view-label", isFull ? "Experiment decision" : "Exploratory breakdown");
    show("verdict", verdict);
    show("memo", memos[verdict]);
    show("lift", pp(delta));
    show("interval", interval ? `95% CI ${pp(interval[0])} to ${pp(interval[1])}` : "Insufficient mature outcomes");
    const treatmentShare = rate(treatment.assigned, control.assigned + treatment.assigned);
    show("assigned", integer(control.assigned + treatment.assigned));
    const srm = report.summary.srm_p;
    const split = `${pct(treatmentShare)} assigned to treatment`;
    show("balance", isFull && srm != null ? `${split} · balance p ${srm < .001 ? "< 0.001" : "= " + srm.toFixed(3)}` : split);
    show("mature", integer(control.mature + treatment.mature));
    show("maturity", `Assigned through ${cutoff < brief.end ? cutoff : brief.end} · snapshot ${brief.as_of} UTC`);
    show("rates", `${pct(p0)} → ${pct(p1)}`);
    show("relative", p0 && delta != null ? `${pct(delta / p0)} relative lift` : "Relative lift unavailable");
    show("media-note", "Spend and CTR use the selected UTC dates. CPA uses mature click dates and last-click confirmed bookings. Missing spend leaves spend and CPA unavailable.");
    show("design", `50/50 assignment by eligible user. ${integer(report.summary.target_per_arm)} users per arm planned for a ${pp(brief.minimum_detectable_lift)} effect at 80% power. Bookings mature after ${brief.booking_days} days plus ${brief.cancellation_days} days for cancellations.`);

    const displayRows = [
        ["Headline", () => brief.control, () => brief.treatment],
        ["Assigned users", a => integer(a.assigned)],
        ["Mature users", a => integer(a.mature)],
        ["Unique confirmed bookers", a => integer(a.bookers)],
        ["Confirmed bookers per mature user", a => pct(rate(a.bookers, a.mature))],
        ["Impressions", a => integer(a.impressions)],
        ["Clicks", a => integer(a.clicks)],
        ["CTR", a => pct(rate(a.clicks, a.impressions))],
        ["Spend", a => a.completeSpend && a.mediaRows > 0 ? money(a.spend, brief.currency) : "—"],
        ["Mature attributed bookings", a => integer(a.confirmed)],
        ["Media CPA", a => money(a.completeMatureSpend ? rate(a.matureSpend, a.confirmed) : null, brief.currency)],
        ["Cancellation rate", a => pct(rate(a.cancellations, a.bookings))]
    ];
    byId("metrics").replaceChildren(...displayRows.map(([label, left, right = left]) => {
        const row = document.createElement("tr");
        const header = document.createElement("th");
        header.scope = "row";
        header.textContent = label;
        row.append(header);
        row.insertCell().textContent = left(control);
        row.insertCell().textContent = right(treatment);
        return row;
    }));
    byId("download-cohort").onclick = () => download(`${scenario}-${snapshot}-simulated-cohort.csv`, report.cohort_daily, cohorts);
    byId("download-media").onclick = () => download(`${scenario}-${snapshot}-simulated-media.csv`, report.media_daily, media);
}


if (typeof document !== "undefined") {
    Promise.resolve(window.campaignReports).then(reports => {
        const {brief, scenarios} = reports.final;
        byId("start").defaultValue = byId("start").min = byId("end").min = brief.start;
        byId("end").defaultValue = byId("start").max = byId("end").max = brief.end;
        byId("start").value = brief.start;
        byId("end").value = brief.end;
        const rows = scenarios.rollout.cohort_daily.rows;
        for (const [filter, index] of [["market", 2], ["device", 3]]) {
            for (const value of [...new Set(rows.map(row => row[index]))].sort()) {
                const option = document.createElement("option");
                option.value = option.textContent = value;
                byId(filter).append(option);
            }
        }
        byId("filters").addEventListener("change", () => render(reports));
        byId("filters").addEventListener("submit", event => event.preventDefault());
        byId("filters").addEventListener("reset", () => setTimeout(() => render(reports), 0));
        render(reports);
    }).catch(() => {
        show("verdict", "Campaign data unavailable");
    });
}
