# S13 · Official marks pilot and independent full-MVP release

**Goal** — Obtain a narrow Faculty marks decision and a separate release decision for the complete Faheem MVP.  
**Delivery leads** — QA/release and the Faculty product owner, with privacy, policy, content, security and platform sign-off.  
**Entry** — Start case and evidence preparation in S01. For the limited pilot, use U21 and the marks-related work from S01–S08 and S12. Include S02 controls for the approved pilot audience and S06 rules for any authoritative outcomes displayed. For broader release, complete S01–S12 and obtain the pilot decision.

## Sprint backlog

### F39 · Executable traceability and full-MVP regression

- [ ] Join each active requirement and preserved requirement to its feature, positive/negative case IDs, responsible reviewer, test or manual run, build revision and evidence. Use the preserved SRS `AT-FR-*` IDs from the [requirement register](traceability.csv) to record the applicable positive and negative outcomes. Resolve the 64 historical backlog stories and 21 defects via their crosswalk. Keep source cases for superseded wording linked to the active expectations.
- [ ] Run FHM-05 E2E and quality, FHM-02 academic cases, DSD cases and marks AC-01–AC-16 across normal Web/API, Telegram, background jobs and actual approved providers. Include migrations, data invariants, adverse/authorization cases, Arabic usability, degraded-mode and recovery checks. Preserve redacted artifacts and rerun failures on corrected builds.
- [ ] Confirm unresolved inputs and exceptions have either approved closure evidence or an explicit No-Go for the affected gate. Record live provider, Faculty data and policy, privacy/RBAC, load, restore, rights/moderation and generation approvals separately.

**Accept** — Every requirement, story and defect has an accountable delivery item and a passed applicable test or approved supersession disposition. All mandatory release evidence links to the candidate build and environment.

### F40 · Approved pilot, staged release and rollback

- [ ] Enroll one approved Course × Academic Year × Exam Session and limited audience. Obtain authorized anonymized initial and correction PDFs, expected row values and row provenance, verified roster, approved roots/layout and scope, and signed pilot owner/stop criteria.
- [ ] Execute pilot S1–S9 and AC-01–AC-16, comparing the published result after both initial and correction runs, using `python manage.py mvp pilot-verify EXPECTED.json` where applicable. Include fallback, identity collision, Drive metadata/deletion, two publishers, crash/restart, student freshness and Q43 delivery. Retain checksums and redacted test evidence.
- [ ] Extend the baseline pilot worksheet through S9 and attach the corresponding execution record for each AC case. Save scenario, expected and actual outcome, pass/fail, evidence location, build and environment, timestamp and reviewer. Link each required S12 marks qualification result. Capture full mixed-load and all-domain restore evidence for the broader gate.
- [ ] Obtain a dated Faculty Go/No-Go scoped to that pilot. Wrong or unverifiable official values, identity mismatch, out-of-order publication, unsafe retry/restore, unauthorized data, or missing mandatory evidence hold expansion. Use rollout toggles and rehearsed recovery to pause affected reads/publication when required.
- [ ] Run the independent full-MVP gate against every delivery area in the [backlog](backlog.md) and [acceptance crosswalk](acceptance-and-decisions.md). Confirm compatibility and live data migration, evidence and approvals, operator monitoring, staged cohort expansion, rollback/recovery and release ownership. Record the written release decision and hand operational support to named owners.

**Accept** — Signed pilot worksheet, official anonymized comparisons and a scoped decision exist. Separately, the full release has signed acceptance for all MVP functions and release gates, documented activation/rollback triggers, and operating ownership.

## Exit and handoff

Deliver the pilot evidence, full requirements verification register, signed full-MVP Go/No-Go and staged rollout/runbook. The checked-in acceptance notes contain local and synthetic results. Live release evidence gets recorded as each authorized run is completed. Use `deploy/acceptance/`, `apps/mvp/pilot.py`, the implementation baseline worksheet and FHM-05.
