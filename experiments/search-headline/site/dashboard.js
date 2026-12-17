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

const tones = {
    "Rollout candidate": "rollout",
    "Inconclusive": "hold",
    "Keep control": "hold",
    "Review cancellation guardrail": "hold",
    "Investigate assignment imbalance": "investigate"
};

const mediaCpa = totals => totals.completeMatureSpend ? rate(totals.matureSpend, totals.confirmed) : null;
const chartMetrics = {
    booking: {
        value: totals => rate(totals.bookers, totals.mature),
        note: "Share of assigned users with a confirmed booking after follow-up.",
        minimum: .01, step: .01
    },
    ctr: {
        value: totals => rate(totals.clicks, totals.impressions),
        note: "Total ad clicks divided by impressions for the selected dates.",
        minimum: .05, step: .05
    },
    cpa: {
        value: mediaCpa,
        note: "Ad spend per last-click confirmed booking, using only mature click dates.",
        minimum: 100, step: 100
    }
};

function renderInterval(interval, delta) {
    const plot = byId("interval-plot");
    plot.hidden = byId("interval-scale").hidden = !interval;
    show("interval", interval ? `95% confidence interval · ${pp(interval[0])} to ${pp(interval[1])}` : "Insufficient mature outcomes");
    if (!interval) return;

    const [low, high] = interval;
    const extent = Math.max(.03, Math.ceil(Math.max(Math.abs(low), Math.abs(high)) * 100) / 100);
    const position = value => 50 + 50 * value / extent;
    plot.style.setProperty("--lo", `${position(low)}%`);
    plot.style.setProperty("--span", `${position(high) - position(low)}%`);
    plot.style.setProperty("--estimate", `${position(delta)}%`);
    show("axis-left", pp(-extent));
    show("axis-right", pp(extent));
}

function renderBars(control, treatment, currency) {
    const name = document.querySelector('[data-metric][aria-pressed="true"]').dataset.metric;
    const metric = chartMetrics[name];
    const values = [metric.value(control), metric.value(treatment)];
    const maximum = Math.max(metric.minimum, Math.ceil(Math.max(...values) / metric.step) * metric.step);
    const format = name === "cpa" ? value => money(value, currency) : pct;
    for (const [index, arm] of ["control", "treatment"].entries()) {
        byId(`${arm}-bar`).style.setProperty("--value", `${100 * (values[index] ?? 0) / maximum}%`);
        show(`${arm}-value`, format(values[index]));
    }
    show("metric-note", metric.note);
    show("bar-zero", name === "cpa" ? money(0, currency) : "0%");
    show("bar-max", format(maximum));
}

function activate(button) {
    for (const option of button.parentElement.querySelectorAll("button")) {
        option.setAttribute("aria-pressed", String(option === button));
    }
}

function render(reports) {
    const snapshot = byId("snapshot").value;
    const scenario = document.querySelector('[data-scenario][aria-pressed="true"]').dataset.scenario;
    const {brief, scenarios} = reports[snapshot];
    const report = scenarios[scenario];
    const filters = Object.fromEntries(["start", "end", "market", "device"].map(key => [key, byId(key).value]));
    const error = !filters.start || !filters.end || filters.start > filters.end ||
        filters.start < brief.start || filters.end > brief.end;
    show("error", error ? "Choose a start and end date within the enrollment window." : "");
    byId("evidence-panels").hidden = error;
    for (const id of ["download-cohort", "download-media"]) byId(id).disabled = error;
    if (error) {
        show("quick-status", "Fix the date range to update the evidence.");
        show("status-label", "Check dates");
        show("verdict", "Check the date range");
        show("memo", "Choose dates inside the enrollment window.");
        show("result-context", "The evidence updates once you enter a valid date range.");
        for (const id of ["control-rate", "treatment-rate", "lift"]) show(id, "—");
        renderInterval(null, null);
        return;
    }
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
    byId("decision-panel").dataset.tone = tones[verdict] ?? "neutral";
    show("status-label", snapshot === "final" ? "Final readout" : "Interim readout");
    show("quick-status", `${verdict} · ${delta == null ? "Booking-rate lift unavailable" : pp(delta) + " observed booking-rate lift"}`);
    show("control-rate", pct(p0));
    show("treatment-rate", pct(p1));
    show("control-headline", brief.control);
    show("treatment-headline", brief.treatment);
    show("source", brief.provenance);
    show("view-label", isFull ? "Experiment decision" : "Exploratory breakdown");
    show("verdict", verdict);
    show("memo", memos[verdict]);
    const ctr0 = rate(control.clicks, control.impressions);
    const ctr1 = rate(treatment.clicks, treatment.impressions);
    const resultContext = {
        "Inconclusive": `Clicks improved from ${pct(ctr0)} to ${pct(ctr1)}, but the booking result did not clear the rollout rule.`,
        "Rollout candidate": `Confirmed booking rate rose from ${pct(p0)} to ${pct(p1)} and cleared the planned threshold.`,
        "Investigate assignment imbalance": "The group sizes departed from the planned split. Investigate how users were assigned before making a campaign decision."
    };
    show("result-context", resultContext[verdict] ?? memos[verdict]);
    show("lift", pp(delta));
    renderInterval(interval, delta);
    const treatmentShare = rate(treatment.assigned, control.assigned + treatment.assigned);
    show("assigned", integer(control.assigned + treatment.assigned));
    const srm = report.summary.srm_p;
    const split = `${pct(treatmentShare)} assigned to treatment`;
    show("balance", isFull && srm != null ? `${split} · balance p ${srm < .001 ? "< 0.001" : "= " + srm.toFixed(3)}` : split);
    show("mature", integer(control.mature + treatment.mature));
    show("maturity", `Assigned through ${cutoff < brief.end ? cutoff : brief.end} · snapshot ${brief.as_of} UTC`);
    show("rates", `${pct(p0)} → ${pct(p1)}`);
    show("relative", p0 && delta != null ? `${delta > 0 ? "+" : ""}${pct(delta / p0)}` : "—");
    renderBars(control, treatment, brief.currency);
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
        ["Media CPA", a => money(mediaCpa(a), brief.currency)],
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
        show("ad-control", brief.control);
        show("ad-treatment", brief.treatment);
        const receipt = byId("prediction-receipt");
        for (const button of document.querySelectorAll("[data-prediction]")) {
            button.addEventListener("click", () => {
                activate(button);
                const choice = button.dataset.prediction === "control" ? "Price-led" : "Flexibility-led";
                show("prediction-status", `${choice} selected. Reveal the outcome when you are ready.`);
                show("prediction-receipt", `Your prediction: ${choice}. Compare your pick with the experiment result.`);
                receipt.hidden = true;
            });
        }
        byId("reveal").addEventListener("click", () => {
            receipt.hidden = !document.querySelector('[data-prediction][aria-pressed="true"]');
        });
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
        for (const button of document.querySelectorAll("[data-scenario], [data-metric]")) {
            button.addEventListener("click", () => {
                activate(button);
                render(reports);
            });
        }
        render(reports);
    }).catch(error => {
        console.error(error);
        show("verdict", "Campaign data unavailable");
    });
}
