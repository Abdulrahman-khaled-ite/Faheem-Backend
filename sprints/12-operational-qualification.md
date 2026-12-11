# S12 · Reliability, security, restore and production capacity

**Goal** — Prove that the deployment keeps official data safe and available through provider failures, worker restarts, load and recovery.  
**Delivery leads** — Platform, database, security and QA with an independent restore operator.  
**Entry** — Start runtime and recovery infrastructure after S01. Qualify the official-marks deployment once the marks workflows and restricted operator paths are ready. Run full mixed-load and all-domain restore qualification on the integrated S03–S11 candidate. U19 and U20 govern production recovery and capacity qualification.

## Sprint backlog

### F33 · Durable operations and priority scheduling

- [ ] Align marks, teaching, guides, projections, reports, notifications and maintenance with a durable operation ID, separate attempt IDs, monotonic version, correlated statuses, safe cancel/pause/retry where allowed and terminal outcomes. Store durable state in PostgreSQL. Rebuild Redis queue entries from due work after broker loss.
- [ ] Give official marks priority, age ordinary work and isolate guide and report scheduling and worker capacity from official publication. Use bounded leases, timeout and retry/backoff with jitter, default 15-minute retry-spacing cap and an alert after five transient failures without making them permanent. Expose waiting, retrying, paused, blocked, superseded and unknown state.

**Accept** — Validate official-first priority, teaching aging, isolated guide/report pressure, broker loss, lease expiry and long provider backoff with saved progress and no duplicate effect.

### F35 · Checkpoints, unknown results and safe replay

- [ ] Recover with immutable source reference, digest and matching profile version. Resume only supported checkpoints and restart an untrusted stage. Reconcile possibly completed publication, copy, deletion or outbound effect before retry. Use attempt/revision fences for stale completions and replay pending internal outbox effects with receipts and operator audit.

**Accept** — Kill/restart the relevant processes before and after commit, interrupt DB/Redis and provider connections, and exercise an unknown result. Prove one official publication, one committed effect, sustained reads and the expected notification terminal policy.

### F36 · Deployment, security and observability

- [ ] Qualify Django Web, workers/scheduler and private extraction/AI runtimes on the Ubuntu/Compose/Nginx candidate with versioned images, TLS, health/readiness, isolated networks, persistent volumes, bounded processing, private artifact verification, short-lived service identity, rotation, least-privilege DB roles and secret management. Fail closed on missing production security configuration. Review root/status routes, migrations, runtime access, deploy smoke tests and rollback against the recorded image and migration versions.
- [ ] Instrument p95/p99 and errors, DB connection/I/O, operation states, queue age, sync delay, extractor/AI failure, outbox/projection freshness, backup and restore checks. Enable synthetic availability monitoring. For policy changes, correction commits, admin role changes and identity exceptions, capture timestamp, actor, action, target, request/correlation ID, result and prior/new references in redacted audit. Protect audit writes and verify tamper detection. Keep prior mark values and secrets out of the audit.
- [ ] Write incident playbooks for mark mismatch, identity collision, source loss, stalled projection, provider degradation and Telegram failure.

**Accept** — Exercise proxy/HTTPS security, least-privilege services, redaction, alerts, health signals and read behavior with non-Core services stopped. Review staging runbook, configuration inventory and escalation with platform operators.

### F37 · Backup, retention, recovery hold and data safety

- [ ] Schedule encrypted, independently usable offsite backups of PostgreSQL and required artifact/snapshot storage. Enforce at most 30 days for backups, operational/notification 30-day defaults and the policy’s redacted security-audit window of 90 days. Keep minimum provenance, active recovery metadata and deletion proof while needed. Clean unneeded temporary marks snapshots 30 days after completion by default under Q196. Pin only still-required references and verify removal from Platform storage, indices, reports, links and caches.
- [ ] Store signed current checkpoint and correction/withdrawal evidence independently of the restored archive. Hold public access and unsafe writes during restore. Reconcile latest valid official values and tombstones, provider links and snapshots, rebuild projections, revoke stale credentials or claim codes as applicable, and reconcile queued/unknown work before reopening.
- [ ] Rehearse restoring an older encrypted backup after a mark correction and content deletion or withdrawal. Measure against approved targets, record controlled resumption and repeat with an independent operator and approved destination.

**Accept** — The older mark, withdrawn PDF, stale report and revoked session cannot resurface. Required valid snapshots, jobs and bindings remain consistent, access stays held on missing evidence, and measured RPO/RTO and restore approval are documented.

### F38 · Production performance and availability qualification

- [ ] Exercise the production-like system with 1,000–5,000 active-account assumptions and 500–2,000 concurrent sessions as provisional scenarios, using mixed authenticated record/search/library reads, Telegram updates, official corrections, queue traffic and Ingestion/AI faults. Measure the documented sub-second record-lookup objective with approved methodology, percentiles and workload. Capture p95/p99, errors, route consistency, queue drain/lag, DB, CPU/memory and I/O.
- [ ] Record local measurements as comparators, including variable results around one second. Tune indexes, query shapes and worker limits using measured results. Approve best-effort availability/degradation limits and alert thresholds against actual capacity.

**Accept** — A repeatable measured report meets the agreed release criteria on the qualified deployment and confirms correct published versions during concurrent corrections. Attach load script revision, dataset shape, endpoint percentiles, bottlenecks and resourcing decision.

## Exit and handoff

Demo restart and unknown-outcome recovery, a monitored capacity run and a held restore with no resurrection. Run the evidence with the qualified deployment before handing S13 a security, operations, restore and capacity sign-off packet. Use `apps/mvp/operations.py`, `recovery.py`, `telemetry.py`, `deploy/`, `deploy/acceptance/` and CI.
