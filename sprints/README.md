# Faheem MVP delivery plan

Faheem serves Damascus University’s Faculty of Information Technology Engineering. This plan covers official marks, academic policy, both student channels, Telegram administration, teaching materials, contributions, Zanqa and the production release. The official marks pilot is the first controlled deployment milestone. Full MVP release includes every delivery sprint.

- [Sprint backlog](backlog.md) gives the build sequence, dependencies and 40 feature work packages.
- [Sprint implementation plans](plans/README.md) give the ordered implementation, acceptance evidence and review for each of the 13 sprints.
- [Requirement traceability](traceability.csv) assigns all 140 current functional, 89 preserved functional and 26 quality requirements to sprint work and evidence targets. It includes the source acceptance case for each preserved functional requirement.
- [Acceptance and decision crosswalk](acceptance-and-decisions.md) maps the named cases, rules, decisions and release gates to delivery work.
- [Sprint verification guide](verification.md) identifies current Django tests and staging commands and the outstanding proof each sprint needs.
- [Historical story and defect crosswalk](historical-crosswalk.csv) maps all 64 inherited stories and 21 defects to their active delivery work.
- [Questions and approval inputs](questions.md) records the inputs the local documents leave unresolved.
- [Source review](source-review.md) records document precedence and changes that affect the implementation.

## Working baseline

Use the existing Django project at `FaheemBE/project` and the active `apps/mvp` services and migrations as the starting point. Inspect the active Web, API, worker, management command and Telegram entry points at the start of each sprint. Reuse implementations that pass the applicable checks and fill verified gaps. The checkout has local MVP changes and acceptance notes. Treat recorded synthetic results as leads to reproduce and attach to the affected item. Check `deploy/acceptance/README.md`, the source, migrations and test fixtures for the latest repo evidence.

Use PostgreSQL as the canonical store and Redis as a recoverable task transport. Django Core owns student identity, academic decisions and publication. Keep the PDF extraction and guide runtimes private and isolated. Keep provider side effects outside database transactions. A single Ubuntu VPS with Compose and Nginx is the documented deployment candidate, subject to measured capacity, recovery and release approval.

## Sprint operating agreement

1. **Plan.** Confirm the entry conditions, existing code and fixtures. Size the work against actual team capacity. Assign one accountable owner for each feature item and an independent reviewer for grade, identity, security and restore changes.
2. **Implement and verify.** Complete the items in dependency order. Track each selected requirement ID to an executable check or a named manual acceptance case. Exercise the normal entry points and add focused negative or concurrency checks wherever existing coverage leaves a documented invariant untested.
3. **Review and hand off.** Demonstrate the sprint outcome on synthetic or authorized anonymized data. Attach build revision, environment, test or case ID, expected and actual outcome, evidence location and reviewer. Hand deferred provider or authority evidence to the exact gate in [questions.md](questions.md).
4. **Close.** Record the release evidence state per item as planned, implemented, verified locally, waiting for approval, or accepted in the release environment. The plans start as planned delivery assignments. Conditional gates allow contract, fixture and local work to proceed while the relevant production path stays held.

## Definition of done

Every sprint needs a reviewed change through the normal entry points, updated affected contracts and runbooks, mapped acceptance evidence, and successful relevant CI checks. Database work must pass a PostgreSQL upgrade and a recovery or rollback rehearsal appropriate to the migration. Exercise privacy and authorization on all exposed paths, redact audit evidence, and confirm unaffected reads remain available during relevant background-service failures. A requirement closes only when its expected behavior and any applicable authority, provider or release-environment conditions have evidence. Sprint plans specify exit demonstrations and the controlling approvals.

Sprint numbering and role assignments are planning choices. Team capacity and calendar dates are unspecified. Use the wave order and entry criteria to commit work. Split oversized work packages at refinement while preserving their requirement and acceptance links.
