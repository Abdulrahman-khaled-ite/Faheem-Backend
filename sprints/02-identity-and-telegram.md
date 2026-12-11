# S02 · Verified accounts and Telegram entry points

**Goal** — A student can register, prove phone ownership, link a record, sign in and recover access with equivalent security on Web and private Telegram.  
**Delivery leads** — Identity and Telegram engineering, with privacy and security review.  
**Entry** — S01 actor, DB and reference contracts. Build against a test verifier and sandbox bot while U04–U06 are pending.

## Sprint backlog

### F30 · Telegram transport and server-side protection

- [ ] Wire authorized production HTTPS webhook registration, removal and status reporting, durable update-ID deduplication and acknowledgments after durable receipt. Share validation and dispatch with isolated local polling. Apply configured secret, body and rate limits, private-chat and callback checks, and user-facing unknown command guidance.
- [ ] Establish role and scope checks at every action and callback, adapter-level session binding, bot restart safety and redacted audit. Define development/production environment separation and test genuine versus rejected updates, duplicates, replay and expired state. Administrative journeys and emergency recovery are completed in S08.

**Accept** — Invalid, oversized and unauthorized inputs have no administrative effect. A valid update creates one intended effect across retries and replays. Authorized configuration can inspect and change webhook state securely, and local polling uses the same durable path.

### F03 · Registration and Syrian phone proof

- [ ] Normalize supported Arabic/Latin input to canonical Syrian `09xxxxxxxx`, validate full name, enforce phone uniqueness and password policy, and implement short-lived one-use proof with challenge rate limits independent of Telegram binding. Pass only needed fields to an approved verifier. Cover outage, replay and concurrency.
- [ ] Complete registration only after phone proof and either an authorized official-record selection or creation of a provisional record. In one PostgreSQL transaction, finalize the account, consume the proof and persist the active academic link and provisional record where applicable. Keep incomplete applicants in the pre-activation flow. Keep registration gated without a trustworthy no-platform-cost ownership mechanism and its live evidence.

**Accept** — Concurrent equal canonical numbers create at most one account. Expired, replayed, forged and absent proof never activates a user. Telegram enrollment on its own cannot satisfy phone proof. A failed claim or link rolls back activation. A verified applicant absent from the official directory completes registration with one linked provisional record. Check AT-FR-AUTH-01 and AT-FR-IDN-08.

### F04 · Login, session, profile and recovery

- [ ] Implement rate-limited phone/password login, approved password hashing, generic failures, idle and absolute expiry, logout and revocation, protected profile and credential changes. Issue cryptographically random, single-use expiring reset challenges stored in protected form. Scope issue and attempt limits to the account/challenge, use uniform reset request responses and a preverified private chat, and consume the challenge on the same commit that changes the password and revokes sessions.
- [ ] Protect bindings against identity mismatch, forwarding or stale queued delivery. Handle lost chat through approved audited re-verification and keep delivery observability private.

**Accept** — Test absent/unbound users, expired code, resend/replay, cross-account reads, simultaneous reset and login, revocation after logout/password change, and equivalent outcomes across channels.

### F05 · Academic record claims and relinking

- [ ] Add bounded, ranked, disclosure-approved candidate selection using normalized Arabic name and appropriate year/ID filters. Support exact official ID only as governed evidence, supervised proof and ambiguity review. Separate account-private fields from academic data.
- [ ] Enforce one active link per account and allow multiple independently verified accounts on one official record. Create a user-submitted provisional record immediately for an authorized student when the official record is absent. Provide evidence-based Replace & Relink with atomic audit. Coordinate with S04 for official identity repair and S08 for staff actions.

**Accept** — Two verified accounts linked to one record see their own account data and share authorized official facts. Similar-name, conflicting-ID and replayed claims cannot bind the wrong student. Provisional replacement carries forward valid links without exposing private data.

## Exit and handoff

Demo registration, linking, sign-in and reset using synthetic proof and a private test bot. Record U04/U05/U06 provider, claim-disclosure and recovery conditions separately. Use `apps/mvp/identity.py`, `telegram.py`, `admin_access.py`, `middleware.py`, routes and student tests.
