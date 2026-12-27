# Hosted release checks

- Managed Auth sign-up, sign-out, sign-in and session issuance succeeded for three explicitly synthetic QA identities.
- The public API denied an unauthenticated POST (401).
- Hosted API verified independent reviewer approval, outsider denial, single-use invitation, old-revision rejection (409), one accepted event, identical replay, conflicting event retention, export and rotated key rejection.
- These QA identities and synthetic events are test fixtures, not customers or pilot participants.
- Postgres role check: runtime role could execute the two application functions, but could not SELECT the events table or UPDATE the audit table.
- Local SQL/forecast test suite: 4/4 grouped tests passed. This executes actual database schema and catalog on PGlite.
- Browser checks: 1440, 768, 390 and 320 px with no horizontal overflow, zero detected axe WCAG A/AA violations of the selected tags; actual JSON downloads of forecast and UCI aggregate and all four evidence cases passed. See browser-check.json. This is an automated public-page check, not a full accessibility or security audit.
- UCI source was independently downloaded and processed using the published CC BY 4.0 license. Aggregate report totals 45,211 records and 5,289 subscriptions. No customer pilot participation is implied.
- Separate verified production Vercel deployment and free-tier database preserve the existing live demos.

Pending: independent humans and consented customer data; production email verification/custom SMTP and broader identity policies; alerting and monitoring reviews; backup/restore drills and manual security/accessibility evaluation.
