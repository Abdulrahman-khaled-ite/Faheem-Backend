# S08 · Telegram administration and operational controls

**Goal** — Give trusted operators a private, scoped console for supported actions and recovery with recorded evidence.  
**Delivery leads** — Telegram integration, security and operations, with nominated Super Admin and independent approver review.  
**Entry** — S02 private transport and identity, S03–S05 operation states, provider and publication fences. For policy commands use S06 contracts. U15 governs live enrolment and authorization.

## Sprint backlog

### F31 · Roles, recovery and operator console

- [ ] Bind roles to trusted numeric Telegram identity. Enforce actor, chat, role, scope and state for every command and callback. A Super Admin alone provisions, changes scope, disables or manages Admin accounts. Provide role-aware help, approved/redacted user listings and stats, webhook and system health views.
- [ ] Complete initial Super Admin bootstrap, trusted approver enrollment and the two-distinct-approver emergency path. Persist trigger, expiry, independent approvals, verified evidence, rebind, audit and session revocation. Test loss/replacement procedures after U15 supplies the authorized protocol.
- [ ] Implement scoped inspection of source, sync state, processing, evidence, jobs and attempts, with constrained configuration and safe source/copy operations. Connect authorized rescan, pause/resume, retry, evidence-bound terminal re-extraction, copy repair/reconciliation and publication recovery to existing services. Require actor/reason and show ignored, accepted or pending outcome. Wire official identity review and Faculty policy actions with their own scopes. Deliver the moderation scope and command boundary for S10 to wire to its human review queue.

**Accept** — Verify action and callback roles, replay, unauthorized mutation, disabled accounts, expiry and conflict checks. An authorized Admin resumes one valid operation with a traceable reason, while an ordinary Admin and a recovery approver each lack automatic role-management authority. Exercise the approved bootstrap and recovery scenario in private Telegram.

### F32 · Registration audit and restricted operational alerts

- [ ] Record searchable, redacted registration audits, scoped Telegram registration notifications and operational alerts for stuck work, source/link failure and Q43 zero reliable correction. Show Q95 partial dispositions on authorized query. Aggregate within configurable default 10 minutes and persist a per-event/per-recipient delivery ledger with eligibility, status and deduplication.
- [ ] On failed or unknown Telegram delivery, retain status and never auto-resend. Only an authorized manual attempt can re-send, with actor/reason and explicit acknowledgement of uncertain outcomes. Separate internal event recovery from external delivery and enforce notification/log retention.

**Accept** — Retry internal outbox delivery without forcing a second Telegram send. Verify legitimate recipients, revocation between scheduling and sending, no sensitive row/account data, FAILED and UNKNOWN terminal behavior, manual resend and status visibility. Run AC-13/14 and the Telegram security and recovery cases.

## Exit and handoff

Demo an operator walkthrough with separate identities, including recovery quorum, rescan, terminal re-extract, redacted audit and manual resend. Record the approved live roles and approver evidence for S13. Use `apps/mvp/telegram.py`, `admin_access.py`, `support.py`, `operations.py`, and the active Telegram management commands.
