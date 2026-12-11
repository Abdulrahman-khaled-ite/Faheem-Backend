# S05 · Transactional marks publication and corrections

**Goal** — Publish safe initial and corrected official results, serve them immediately, and recover downstream work without multiple publications.  
**Delivery leads** — Academic Records and PostgreSQL engineering, with independent Faculty and QA review.  
**Entry** — S01 scope constraints, S03 staging/order contract, S04 verified manifest and supported identities. Use synthetic scope until U07–U10 and pilot authorization are ready.

## Sprint backlog

### F13 · Stable publication scope and official write boundary

- [ ] Automatically publish an eligible Faculty marks document once the domain checks pass. Resolve the pre-created Course × Academic Year × Exam Session scope, use `transaction.atomic()` and a PostgreSQL row lock on that scope, including first publish. Recheck version, attempt, evidence, approved managed copy and latest locally observed source eligibility under the lock after a best-effort remote check.
- [ ] Commit one current grade per record/scope, approved identity changes when required, official components, provenance, scope/version metadata, and outbox together. Enforce year/slot relationships, bounded numeric/null reasons and one writer. Block any direct grade editing through APIs, Telegram, ordinary Django Admin and private services.

**Accept** — An eligible Faculty document publishes without per-document Admin approval. Two concurrent first publishers yield one winning version and one set of effects. An exception while writing accepted rows rolls back the transaction. An inconclusive network or DB response requires reconciliation before a retry.

### F14 · Correction ranking, fallback and no-change

- [ ] Apply full-replacement source plus row-level fallback from the latest committed set. Preserve current values and original provenance for omitted, blank, unreadable, unresolved or conflicting rows and unchanged grades. Select only independently reliable replacement rows after a valid document context check.
- [ ] Protect committed results when a preferred newer source is invalid, inaccessible, or superseded during processing. Prevent an older source from winning because a newer observation is temporarily unavailable. Before commit, confirmed source deletion stops its publication. After commit, preserve last valid results and manage copies independently.
- [ ] Fingerprint the effective published set consistently across row order/replay. Distinguish processing-only, no-change and official change. Capture approved component-only semantics under U11 and require deterministic evidence for any official component change. Re-extract a verified source for a documented Faheem error. Correct an incorrect official source with a new official document. Withdraw obsolete copies and caches via S03/S12 and track only non-value history and protected necessary evidence.

**Accept** — Run AC-01–AC-09 and AC-11 for the applicable work, including same-final/component correction, no-op preserving provenance, older-source blocking and deleted candidate handling. Test version/copy races against PostgreSQL.

### F15 · Immediate results and pending status

- [ ] Surface marks from the committed scope independently of derived state. Keep initial zero reliable rows pending. Preserve prior official values on correction with zero reliable rows and emit one restricted Q43 operational event. Expose partial processing details through authorized query under Q95. Restrict impact notices to verified affected students where allowed. Expose dated stale or updating summaries alongside current marks.

- [ ] Make authorized links for committed Faculty marks copies available under the approved disclosure policy. A source PDF can contain multiple students' marks. Check its audience separately from authorization for an individual result or generated report. Verify the current managed revision before serving any approved download, and keep the result available when the copy is temporarily inaccessible.

**Accept** — AC-12/13/15. Exercise initial empty cases, a correction with no accepted changes, and later derived completion. Web and Telegram show the same publication and freshness status after their adapters are wired. Direct access to a withdrawn, replaced or unauthorized source copy fails while authorized individual marks remain readable.

### F16 · Projection invalidation and refresh

- [ ] Fence derived reads/writes by input revision and fingerprint. Invalidate affected annual and cumulative results, status, rankings, search and report references. Rebuild idempotently and prevent old workers from clearing newer staleness. Invalidate on publication and governed curriculum, roster, enrollment or policy changes. Hand rule outputs to S06 and channel presentation to S07.

**Accept** — Late or duplicate events leave current derivations intact. One valid correction invalidates the intended records, preserves relevant stale date and reconverges without changing official inputs.

### F34 · Transactional outbox and effect-aware delivery

- [ ] Use durable event IDs, scope and publication versions, per-consumer receipts and idempotent handlers. Distinguish operational progress, processing/no-change and publication effects. Recover undispatched events with compare-and-set or equivalent leases. Separate recoverable internal dispatch from terminal Telegram sends, addressed in S08.

**Accept** — AC-10 and DSD-TST-OPS-01. Inject failure around commit and inside a consumer. Read the one durable publication and prove effect-aware replay.

## Exit and handoff

Demo one course–year–session from authorized fixture bytes to changed and unchanged official grades, a private read after extractor outage, fallback evidence and one recoverable outbox event. Use `apps/mvp/publication.py`, `operations.py`, `academic.py`, migrations and publication/concurrency tests. Pass official or staging activation only after the applicable gates in S13.
