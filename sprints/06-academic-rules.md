# S06 · Academic calculations, annual evaluation and policy

**Goal** — Derive traceable student outcomes and averages from current official marks and applicable Faculty rules.  
**Delivery leads** — Academic Records and Faculty policy owner, with QA review of worked cases.  
**Entry** — S01 versioned catalogue and enrollment, S05 current grade/refresh contract. Use illustrative fixtures while U03/U12 approval is pending.

## Sprint backlog

### F17 · Policy authority, scope and activation

- [ ] Use a versioned constrained policy model with rule scope, citation/authority, applicability dates, precedence, retroactivity decision and versioned evaluation. Keep activated versions immutable. Add scoped Telegram draft, evidence preview, approval/activation and audited rollback or explicit supersession. Implement the authorized override of the maximum carried-course count for promotion in one designated Academic Year. Record its signer, reason, prior threshold and applicable policy version. Use the configured default in later years and preserve historical outcomes and numeric official marks.
- [ ] Record Faculty-reviewed rules covering threshold, eligible periods, absence, conflicts, supporting evidence and affected cohorts. Plan approvals and policy backfill safely across historic years. Block authoritative outcomes where prerequisites are ambiguous or absent.
- [ ] Reuse the promotion-limit rule and its authorized policy path where they can express and audit the year-specific override. Preserve the existing per-course carried-membership correction as a separate outcome with its own evidence.

**Accept** — Missing, overlapping, out-of-scope or unauthorized policies cannot activate. An approved policy is effective only for its intended periods, programme/cohort and conditions. Run AT-FR-REC-12 with a signed override in year Y and confirm the default in Y+1, the prior outcome in Y−1 and unchanged official marks.

### F18 · Effective attempts, carried courses and averages

- [ ] Resolve the latest eligible session per canonical course under the applicable period’s policy, including absence, no attempt, incomplete and ambiguous order. Use the latest lower grade when eligible. Preserve per-try results and compute attempt counts and distinct carried courses across history, plus never-attempted applicable curriculum.
- [ ] Calculate the unweighted mean of original numeric marks of eligible passed courses using each course once. Annual groups use the original global Study Year, and cumulative uses the union of eligible courses. Treat empty eligibility as null/unavailable and preserve the original numeric mark for a course passed by assistance. Publish consistent chart-ready values and provenance for S07.
- [ ] Define shared percentage formatting so Web, Telegram and PDF agree on two-decimal display for computed annual and cumulative values in the 0–100% range. Apply display rounding after calculation. Keep undefined values unavailable. Include the applicable policy version and source revision in eligibility output and in the inputs handed to rankings under BR-GATE-03.

**Accept** — Worked fixtures show later 55 replacing earlier 80 when eligible, a later-year retake credited to the original Study Year, one carry for repeated failures, 58 retained for an eligible assisted pass, and no fabricated zero average.

### F19 · Year-end readiness and decisions

- [ ] Reconcile final approved calendar, enrollment, expected courses and published slots by Academic Year. Record period state, completeness, missing evidence and timestamps. Gate year-end decisions on complete approved inputs and leave incomplete periods pending or blocked.
- [ ] Deliver outcomes for passed, passed with assistance, promoted/carried, failed, supplementary and graduation as governed by approved Faculty policy. Evaluate assistance over distinct outstanding courses from the full career, with standard and exceptional scopes and no numeric mark edits. Store separate academic outcome, assistance, supplementary and graduation statuses. Refresh affected ready or pending periods after authorized changes.

**Accept** — Invite Faculty verification of dated worked examples for no carries, normal promotion, repeated carries, assistance, supplementary, failure and graduation. Include the documented 0/1–4/5+ carry boundaries, 58/59 patterns and the 9/10 exceptional-decree examples in the approval review. Apply these fixtures as official rules only where signed policy confirms their conditions. Check pending before close, policy changes across periods, and recalculation after correction or corrected enrollment.

## Exit and handoff

Demo annual and cumulative calculations, signed rule preview with audit, and completion-gated year-end evaluation. Hand current, stale and unavailable payloads to S07, rules/admin actions to S08 and final validated policy evidence to S13. Use `apps/mvp/academic.py`, `reference.py`, `operations.py`, and the academic and rankings suites.
