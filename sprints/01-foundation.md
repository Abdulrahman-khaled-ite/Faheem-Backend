# S01 · Django foundation and academic catalogue

**Goal** — Run a recoverable Django Core on local PostgreSQL with an auditable, scoped academic catalogue.  
**Delivery leads** — Django Core and database engineering, with platform and Faculty-data review.  
**Entry** — Working tree and source baseline inventoried. Start U01, U02 and U03 in parallel with synthetic work.

## Sprint backlog

### F01 · Core runtime and ownership

- [ ] Walk the active URL routes, worker commands, tables and service permissions against ADR-001–003 and TDR-01–06. Record the Django amendment and the mapping from Laravel-oriented designs to Django URLs, middleware, services, migrations and background workers. Keep authentication, academic rules, Drive, content, reporting, operations and provider adapters behind explicit service boundaries.
- [ ] Review versioned REST/JSON and OpenAPI, in-process interfaces, Telegram HTTPS webhook, async status and result contracts, stable error codes, public versus private routes, and settings for local and deployed environments. Define principal and actor context, authorization scope, correlation ID and idempotency key at the applicable boundaries.
- [ ] Provide the local PostgreSQL operation store and Redis worker entry points needed by S04. Keep handlers for long operations out of the web request path. Qualify broker-loss recovery and workload isolation in S12.
- [ ] Verify PostgreSQL schema ownership, migration principal, least-privilege Web and worker DB roles, private extraction and guide networks, secure settings and secret rotation hooks. Establish CI on PostgreSQL, supported Django static storage/serving, liveness/readiness and signed service requests. Plan the full TLS/short-lived identity and deployment rehearsal in S12.

**Accept** — Fresh Compose boots and readiness checks PostgreSQL. Web can read authorized data and cannot mutate official marks. Extraction and guides have no grade-write access. Validate Django checks and the equivalent architecture and OpenAPI review.

### F02 · Reference catalogue, curriculum and migration

- [ ] Model global original Study Year, Academic Year, department, stable canonical Course and aliases, year-specific offerings, dated sessions, assessment slots, pre-created publication scopes and period calendars. Preserve composite relationships and independent sessions. Represent versioned curricula and approved equivalences or replacements with effective dates and auditable migrations where the Faculty provides them.
- [ ] Stage checksummed reference data and annual enrollment or roster imports with authority, source, versions, preview, rejection reasons and idempotent application. Record historical/current data reconciliation, approved legacy data exclusions and downstream invalidation. Supply S04 with verified annual identities and S06 with the enrollment, planned assessments and evidence necessary for completeness.
- [ ] Compare the conditional ERD, data dictionary and candidate SQL with current Django migrations. Plan dependency order, data backfill, counts and invariant checks on dry runs, compatibility adapters or a client transition under DEC-05, and a rollback that preserves official data. Rehearse forward/reverse on disposable databases and restored representative data.

**Accept** — Replay import and upgrade without duplicate references or dropped history. Load the next Academic Year and verify that prior offerings, enrollments and applicable policy references still resolve as of their original periods. A repeated course keeps the same Course and original Study Year. Cross-year slot relationships fail closed. Run the legacy client contract suite and reconcile source counts, imported records, rejected/unmatched records and rollback results against the cutover checklist.

## Exit and handoff

Demo the restricted stack, seed preview/apply and two sessions for the same course. Hand the scoped catalogue, approved contract inventory and schema review to S02–S06. Keep live migration and unsupported reference rules gated by U02 and U03. Use `project/settings.py`, `project/urls.py`, `apps/mvp/reference.py`, `apps/mvp/migrations/`, `deploy/` and CI.
