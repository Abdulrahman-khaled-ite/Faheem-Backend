# Sprint verification guide

Use the [requirement register](traceability.csv) for the requirement IDs and [acceptance crosswalk](acceptance-and-decisions.md) for named scenarios. The commands below identify the checks available in this checkout and the evidence to add for each sprint. The repository's [feature evidence index](../deploy/acceptance/features.json) has more test selectors, and the [acceptance notes](../deploy/acceptance/README.md) record previous runs and open conditions.

## Run and record the checks

- From `FaheemBE/project` run `python manage.py check`. On an isolated PostgreSQL test database, run `python manage.py test apps.mvp.tests --noinput`. Use the same PostgreSQL migration, rollback and reapply sequence as [Core CI](../.github/workflows/mvp-core.yml) on disposable data. SQLite cannot verify PostgreSQL constraints, row locks or transactions.
- From the repository root, run `python -m unittest discover -s services/ingestion -v` and `python -m unittest discover -s services/guides -v` for the private service suites. Run `python deploy/acceptance/check_runtime.py` with a running Docker engine for CI's isolated Compose smoke test. Use the [deployment runbook](../deploy/README.md) for staging configuration, the managed test database and isolated restore.
- Run a targeted Django check with `python manage.py test <selector> --noinput`. Keep the full relevant suite as the regression gate when dependencies change. For each acceptance case, record the requirement ID, code revision and working-tree changes if any, environment, test or fixture version, expected result, actual result, evidence location and reviewer. Identify whether the result came from a unit test, local synthetic integration, authorized staging or the official pilot.

## S01 · Django and data foundation

Use `apps.mvp.tests.test_cutover` and `apps.mvp.tests.test_academic.FacultyReferenceTest` to cover legacy artifact compatibility and reference imports. Run the Compose smoke test for runtime roles, PostgreSQL and Redis boundaries, and a published-mark read. On a copied dataset, reconcile the seeded catalogue, historical cohort and assessment references, approved legacy API contracts, rejected rows and rollback counts. Attach the schema/contract review and cutover reconciliation. [Sprint plan](01-foundation.md)

## S02 · Identity and Telegram transport

Start with `apps.mvp.tests.test_student.StudentAndTelegramTest` and `apps.mvp.tests.test_audit_workflows.AuditWorkflowTest`. The current `identity.register` and separate claim/provisional endpoints are the baseline for the registration change. Add evidence through Web/API and the Telegram handoff that a failed link leaves no activated account, a valid provisional record is linked at activation, and concurrent/retried proof cannot create two accounts. Exercise lost chat, webhook replay, private binding and claims with a sandbox bot, a synthetic verifier and then the approved U04–U06 inputs. [Sprint plan](02-identity-and-telegram.md)

## S03 · Drive and published copies

Use `apps.mvp.tests.test_drive_sync` for ACL checks, persisted page replay, expired tokens and provider reconciliation. In the approved test folders, run `python manage.py mvp drive-preflight`, then exercise scheduled polling and scoped rescan. Capture redacted evidence for real provider move/deletion, year folder placement, published-copy probing and repair. Report discovery and visibility lag separately. [Sprint plan](03-drive-and-storage.md)

## S04 · PDF ingestion and annual identity

Use the private extraction suite, `apps.mvp.tests.test_publication.OfficialMarksTest` and the identity checks in `apps.mvp.tests.test_audit_workflows`. Register approved fixture profiles with `mvp register-profile FILE`. Compare the expected pages and rows with the document summary, valid-row dispositions, blocked contexts and annual identity resolution. Prove that a new independently verified identity can publish with its grade atomically, and that rejected or contested rows are traceable without exposing private row contents. [Sprint plan](04-marks-ingestion.md)

## S05 · Transactional publication and correction

Run `apps.mvp.tests.test_publication` and `apps.mvp.tests.test_publication_crash` on PostgreSQL. Read the committed version and marks after initial publish, no-change replay and a mixed correction with fallback. Check an untouched second exam session, old-copy withdrawal, authorized source downloads, pending/stale state, and replays after failures on either side of commit. Record publication versions, digests and outbox receipts with expected AC case outcomes. [Sprint plan](05-official-publication.md)

## S06 · Academic rules and year-end outcomes

Run `apps.mvp.tests.test_academic`, plus scoped policy and carried-course tests in `apps.mvp.tests.test_audit_workflows`. The existing per-course `/carried_override` command corrects carried membership on a record. For FR-REC-12, also exercise the Academic Year promotion-threshold override, including the default in the following year and historical reproducibility. Compare the output, policy version and original numeric grades with Faculty-authorized fixtures for all required outcomes. [Sprint plan](06-academic-rules.md)

## S07 · Student channels and reports

Use `apps.mvp.tests.test_rankings`, `apps.mvp.tests.test_student` and `EnrollmentSnapshotTest` in `apps.mvp.tests.test_academic`. Run the [Playwright and axe check](../deploy/acceptance/portal_accessibility.cjs) with the environment and fixtures in the [accessibility instructions](../deploy/acceptance/README.md#arabic-portal-accessibility). Run the [Arabic report fixture](../deploy/acceptance/rtl_report_fixture.py) with the deployed PDF renderer and review extracted text and page layout. Record Web/API/private Telegram parity, Arabic assistive-technology results, allowed fields and authorization after correction or link changes. [Sprint plan](07-student-journeys.md)

## S08 · Telegram administration and recovery

Use `apps.mvp.tests.test_audit_workflows`, `apps.mvp.tests.test_student` and the AC-14 test in `apps.mvp.tests.test_publication`. Verify every configured operator and callback scope with distinct sandbox identities. Check live webhook status through `mvp telegram-webhook status`, then walk through authorized bootstrap, independent recovery, correction alert delivery, failed or unknown sends and manual resend. Record the action, actor scope and outcome with redaction. [Sprint plan](08-telegram-administration.md)

## S09 · Faculty library

Use `apps.mvp.tests.test_content.ContentTest` and the teaching validation and archive tests in `apps.mvp.tests.test_audit_workflows`. Rehearse a Faculty upload, new revision, archive search, scoped administrative rescan and actual managed PDF download. Compare Web/API/Telegram visibility and verify interrupted access and safe repair while grades remain available. Record authorized provider-side evidence of archive, digest and withdrawal. [Sprint plan](09-faculty-library.md)

## S10 · Contributions and curated resources

Use `apps.mvp.tests.test_content.CuratedResourcesTest` and the moderation tests in `apps.mvp.tests.test_audit_workflows`. Extend the evidence for FR-COM-02–06 with verified original-file retrieval, date and display-name attribution, year-independent tip submission, student-authored ordered software setup steps, and the scoped Zanqa collection. Preserve moderation state and authorship when adapting existing content. Exercise actual scanner receipts, authorized human moderation and provider withdrawal under U16/U17. [Sprint plan](10-contributions-and-resources.md)

## S11 · Zanqa source-grounded guides

Run the guide service suite and the Django guide tests in `apps.mvp.tests.test_content` and `apps.mvp.tests.test_audit_workflows`. Use the approved gateway and evaluation fixtures to check every generated citation, archived-source eligibility, missing topics, generation time and error reports. Demonstrate fallback under timeout, withdrawal, queue failure and provider unavailability while marks remain readable. Record model and source revisions and the Arabic evaluation result. [Sprint plan](11-zanqa-guides.md)

## S12 · Operations, security and recovery

Use `apps.mvp.tests.test_operational_visibility`, `apps.mvp.tests.test_publication_crash`, `apps.mvp.tests.test_recovery` and the Compose smoke test. Use `mvp status` and `mvp metrics` to collect queue, outbox, projection and provider lag. Rehearse failure and replay, then run the independent checkpoint and held restore procedure. Exercise the [k6 scenario](../deploy/load.js) with [synthetic load seeding](../deploy/acceptance/seed_load.py) and the [correction workload](../deploy/acceptance/load_corrections.py) per the runbook. Preserve client and gateway timings, generator resource use, correctness checks during corrections, observed recovery times, and the restore decision. [Sprint plan](12-operational-qualification.md)

## S13 · Official marks pilot and full release

Start with the pilot CLI test in `apps.mvp.tests.test_recovery.RestorePreparationTest`. In the approved pilot scope run `python manage.py mvp pilot-verify EXPECTED.json` for both initial and corrected publications. Include expected grade or missing reason, source digest, and job ID and disposition counts for the cases that exercise job evidence. Keep grade-bearing fixtures in the authorized pilot environment. Record every S1–S9 and AC-01–AC-16 result, then the separate full-MVP verification and decision. [Pilot procedure](../deploy/acceptance/README.md#official-marks-pilot) · [Sprint plan](13-pilot-and-release.md)
