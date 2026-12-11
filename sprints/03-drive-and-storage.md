# S03 · Faculty Drive and managed storage

**Goal** — Discover eligible official files and maintain trustworthy, private managed copies with a recoverable inventory.  
**Delivery leads** — Drive integration and platform engineering, with Faculty Drive ownership review.  
**Entry** — S01 scope catalogue and runtime. Use authorized test folders or a fake Drive while U07 and U08 are pending.

## Sprint backlog

### F06 · Approved roots and distinct Drive identities

- [ ] Configure the read-only Faculty official root and the distinct writable, private Platform Managed Drive with independent least-privilege principals. Map marks folders to Academic Year and scope, and teaching roots to course and period. Validate provider IDs, parent and ancestry, allowed shared-drive boundaries, type and managed-destination exclusion. Persist source, parent, path/view metadata and copy identity safely.

**Accept** — Provider preflight records redacted ACL evidence. The Faculty principal cannot mutate source files. A stray source, forbidden subtree, wrong course/root or public managed target fails eligibility without a copy or disclosure.

### F07 · Discovery, filtering and reconciliation

- [ ] Complete recursive bootstrap, paged root polling with durable progress, full daily reconciliation, periodic detection of additions, edits, renames, moves and confirmed removals, and durable classification of marks/corrections/teaching. Resume from lost/expired scan state, isolate provider throttling/outage, record sanitized health and miss counts, and expose scoped rescan via S08.
- [ ] Use default five-minute marks polling with configuration and periodic full reconciliation. For teaching, verify its approved sync/checkpoint strategy against DSD-02. An optional provider wake-up signal needs persisted catch-up and reconciliation. Use idempotent enqueue and preserve official priority with aging for teaching.

**Accept** — Restart midway through a page, replay it, change a file while scanning, simulate rate limiting, restore provider access and reconcile one missing item without duplicate work. Measure provider change-to-discovery and change-to-visibility lag against the approved U20 sync freshness target.

### F08 · Immutable revisions and source precedence

- [ ] Separate content digest/revision from mutable metadata observations. Persist a private immutable protected snapshot, provider ID/version and qualified discovery order. Rank by `modifiedTime`, then `createdTime`, then discovery order backed by changed bytes. Handle metadata-only order corrections, proof of source eligibility, and superseded attempts. Feed explicit availability/deletion status and current-source evidence into S05.

**Accept** — Identical bytes under a rename avoid re-extraction, changed bytes produce a new snapshot, metadata changes can alter priority, transient inaccessibility cannot promote an older source, and confirmed deletion has the correct before/after commit behavior.

### F09 · Verified copies, archives and repair

- [ ] Stage and verify copies before publication using destination allowlist, digest, size, type and actual restricted readability. File managed marks PDFs under their calendar Academic Year and persist the managed folder reference. Promote links only on owner commitment. Probe published copies regularly as well as on access, report inaccessible links to authorized Telegram operators, and reconcile both drives against PostgreSQL. Support authorized repair without introducing a new academic publication. Preserve valid earlier-year files and permitted teaching archives. Revoke obsolete copies, caches and links with verification, tombstones and S12 recovery inputs.

**Accept** — Verify staged/current/archived/revoked transitions and retryable cleanup. Exercise public/wrong-digest copies, link outage and repair, deletion before and after commit, and deduplication of redacted alerts.

## Exit and handoff

Demo approved-root inventory → immutable snapshot → verified staging, followed by outage/reconciliation. Hand revision, scope, copy status and source fencing contracts to S04/S05 and teaching adapters to S09. Live folder provisioning and provider behavior are U07/U08. Use `apps/mvp/drive.py`, `storage.py`, `reference.py` and Drive tests.
