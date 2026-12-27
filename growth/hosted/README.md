# Campaign Ledger — hosted workspace

[Hosted workspace](https://campaign-ledger-workspace.vercel.app/) · [C++ evidence studio](https://campaign-ledger-evidence-studio.vercel.app/)

A free-plan pilot implementation, separate from the original C++ deployment.
It provides authentication via Managed Better Auth, PostgreSQL-backed role
membership, append-only application audit actions, a persistent event intake,
commercial sensitivity forecasts, and a licensed historical marketing readout.

## Reviewer-first public demo

No account is required: play the optional three-decision recruiter challenge (grounded in the immutable synthetic reports), or skip straight to the full dashboard. Switch the four recorded experiment cases, inspect
the decision gates and interval, download exact report revisions, simulate an
approval and its supersession by corrected evidence, adjust the hypothetical
budget, and examine licensed historical channel aggregates. The public
approval preview is in-memory; real independently assigned approvals require
the authenticated workspace. The responsive design includes keyboard focus
styles, reduced-motion support, self-hosted open-source fonts and report
downloads. Browser tests exercise all four outcomes, approval correction,
forecast presets, six downloads and automated axe checks at 1440, 768, 390
and 320 px.

## Review and pilot

1. Sign in to the workspace. Create a private workspace (one owned workspace per identity).
2. Publish a catalog report. The hotel cases are synthetic; the UCI case is public observational data.
3. Submit the current revision; create a one-time 24-hour reviewer invitation.
4. Share the invitation **privately** with a real independent colleague who signs in with a different identity. They accept it and inspect/approve/request changes.
5. Publish a correction. The old revision remains historical and cannot be reviewed again. The new revision starts as draft.

A reviewer cannot publish, issue an invitation or rotate an ingestion key.
The database serializes revision transitions using a workspace row lock. A
review is bound to both revision number and exact report ID. Authentication
alone does not confer workspace access. Invitations are random bearer
capabilities, hashed at rest, consumed once, and expire after 24 hours.
Send them only to an intended recipient. A separate person must still be
verified by the pilot coordinator; different accounts are not proof of
independent people. No adoption or pilot participation is asserted.

## Continuous intake

Rotate a workspace-specific key from the owner interface. Send up to 500 original
v1-contract events at a time. Only pseudonymous/nonpersonal event IDs; no
customer demographics, emails, payment data, or sensitive records.

```sh
# Set TOKEN via a private environment variable.
curl --fail-with-body https://campaign-ledger-workspace.vercel.app/api/workspace \
 -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
 --data '{"op":"ingest","events":[{"event_id":"demo-1","campaign_id":"synthetic","event_type":"impression","event_time_ms":1735689600000}]}'
```

The SQL transaction commits valid events and counts accepted, duplicate and
conflicting records. An identical replay is safe, while changed payloads
preserve the first value. Workspace-level locking serializes writes and key
rotation; the new key invalidates the previous one. The UI reads persisted
counts and last intake time. The paginated NDJSON export (1,000 records/page)
matches the C++ event contract and can be passed to the existing local HTTP
engine. This hosted intake is **PostgreSQL**, not a continuously running C++
WAL process. The original C++ recorded recovery tests remain independent.
The service is request-driven, subject to free-tier limits, and caps events at
100,000 and batches at 100,000 per workspace. No production SLA is promised.

## Public data

The separate UCI aggregate report is from the actual 45,211-row bank-full.csv,
credited and licensed CC BY 4.0. See [reproducible source analysis](../public_data/analyze_bank.py)
and [aggregate report](../public_data/bank-report.json). It contains 5,289
observed subscriptions (11.70%) and recorded last-contact channel counts.
The dataset is observational and lacks campaign spend or random assignment;
do not interpret differences as causal, calculate ROI, or treat records as
independent unique customers. No demographics or row-level data are published.

## Forecast

The optimizer allocates a fixed hypothetical budget in 200 increments to maximize
a concave logarithmic response derived from two editable reference inputs.
It compares equal allocation, reports expected modeled bookings and hypothetical
contribution after media spend, and applies an editable percentage sensitivity
range. The assumed response shape and range are not measured from UCI or a
hotel pilot and are not statistical confidence bounds. No spend is executed.

## Deploy and test

This is a Vite UI and Vercel Node API. Apply schema.sql and seed.sql once to a
fresh dedicated database. Use a restricted database login with no direct
table privileges, only USAGE on cl and EXECUTE on cl.command and cl.ingest.
Do not reuse owner credentials. Configure Managed Better Auth, trusted origin,
and encrypted DATABASE_URL, NEON_AUTH_BASE_URL, NEON_AUTH_JWKS_URL,
VITE_NEON_AUTH_URL and APP_ORIGIN. Never commit secret credentials. The Auth URL
is public, not a credential. Review CSP against the intended origin on every
deploy. Use a new isolated DB for QA. User roles are enforced in the SQL API;
the identity subject is verified against the managed signing key and issuer.

```sh
cd growth/hosted
npm ci
npm test
VITE_NEON_AUTH_URL=your-public-auth-url npm run build
npx playwright install --with-deps chromium
# Serve dist on port 8767 and the generated evidence directory on 8768.
EVIDENCE_TEST_URL=http://127.0.0.1:8768 npm run test:browser
```

Browser tests check public pages at 1440, 768, 390 and 320px, WCAG automated
axe checks, exact report JSON and forecast downloads. Local SQL tests use
PGlite with the real migration and seed. They exercise isolated membership,
invites, approval, stale rejection, ingestion, conflicts, key rotation,
and the forecast constraints. Hosted tests are explicitly synthetic;
not customer pilots. This is not a certification of WCAG or a professional
security audit. Manual keyboard/screen reader checks, abuse/rate limiting
at deployment edge, configured production email verification/SMTP,
backup/restore drills, live alerting and consented customer pilots remain
release gates. Managed JWT expiry means sign-out does not immediately revoke
an already issued token. No data retention SLA or customer privacy agreement
is supplied yet.
