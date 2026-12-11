# Faheem Backend Requirements Audit

30 November 2026 · `main` at `8cef946` · current working tree, including uncommitted MVP code

For changes implemented and verified after this baseline audit, see the [current release qualification and open gates](../deploy/acceptance/README.md).

## Release verdict

**The official-marks pilot and full MVP release gates remain unmet.** The working tree now contains an end-to-end marks path from configured Faculty Drive polling to Core publication and student reads, alongside an Arabic Web portal, private Telegram commands, a teaching library, contribution review and a source-grounded extractive guide service. The implementation closes many gaps from the November 27 audit. A reproduced correction regression prevents treating current official marks as safe to publish. Provider, Faculty, load and recovery acceptance also remain outstanding.

**255 requirements assessed** with 65 fully implemented, 175 partially implemented, 12 missing and 3 unverified. The total combines 140 current MVP functional IDs, 89 preserved functional IDs and 26 quality IDs. Each is listed once in its respective requirement register with an implementation finding. The decision, acceptance, rollout and historical crosswalks below are additional.

- Current MVP functional (140) — 40 fully implemented, 95 partially implemented, 4 missing, 1 unverified.
- Preserved functional (89) — 23 fully implemented, 58 partially implemented, 8 missing, 0 unverified.
- Quality requirements (26) — 2 fully implemented, 22 partially implemented, 0 missing, 2 unverified.

### What the active system does

- **Official marks.** Read-only Faculty Drive root → paged polling → immutable revision/snapshot → PostgreSQL job and Redis worker → isolated digital PDF extraction → validated encrypted artifact and managed copy → Core identity matching and locked current-grade transaction → durable outbox and async academic projection. Student reads query the committed grade independently of extraction. The path was exercised with synthetic components. [drive.py](<../FaheemBE/project/apps/mvp/drive.py#L239>) · [ingestion.py](<../FaheemBE/project/apps/mvp/ingestion.py#L147>) · [publication.py](<../FaheemBE/project/apps/mvp/publication.py#L108>)
- **Academic data.** Core keeps global Study Year separate from Academic Year, canonical course separate from offerings, and an annual exam number separate from a permanent student record. The policy engine supports result ordering, numeric averages, limited assistance and gateable year-end state. [reference.py](<../FaheemBE/project/apps/mvp/reference.py#L53>) · [academic.py](<../FaheemBE/project/apps/mvp/academic.py#L89>)
- **Student and Admin channels.** Web/API and Telegram share account, results, library and guide services. Private account data remains owned by each verified account, even when two accounts share one official record. Admin uses scoped private Telegram commands with an approval quorum for pre-enrolled recovery requests and an alert delivery ledger. [identity.py](<../FaheemBE/project/apps/mvp/identity.py#L233>) · [telegram.py](<../FaheemBE/project/apps/mvp/telegram.py#L185>) · [admin_access.py](<../FaheemBE/project/apps/mvp/admin_access.py#L12>)
- **Content and Zanqa.** Faculty teaching and student PDF contributions have separate ownership gates. Approved source excerpts feed a private quote selector which returns citations or source-only fallback. [content.py](<../FaheemBE/project/apps/mvp/content.py#L75>) · [content.py](<../FaheemBE/project/apps/mvp/content.py#L199>) · [server.py](<../services/guides/server.py#L10>)

### Findings that block release

1. **Older official marks can be republished.** A newer version of the current source failed its document-context check. Core excluded that observation and selected an older source. In a synthetic PostgreSQL probe, with the older managed copy available, publication changed the current mark from 75 to 51. The worker can stage a copy when it needs one. Ranking needs to preserve the last valid result through this transition, including decisions about when provider metadata can lower the current source’s priority. [publication.py](<../FaheemBE/project/apps/mvp/publication.py#L30>)

2. **PDF context approval and durable row evidence are incomplete.** The extractor compares each page with approved profile rectangles. The profile JSON is stored independently of the publication slot, and Core accepts the resulting boolean. An approved root can therefore be misconfigured with an unrelated profile. Unmatched rows are dropped, and the full manifest expires without a durable, inspectable per-row fallback/rejection record. [ingestion.py](<../FaheemBE/project/apps/mvp/ingestion.py#L147>)

3. **Component-only changes and stale summaries lose information.** A synthetic 75 → 75 correction whose written component changed from 25 to 30 ended as no_change and retained 25. The code fingerprints final value and missing reason and ignores components when finals are equal. The contract needs to specify which component-only changes carry official effect. Publication also clears prior derived content, so pending can display without the previously computed, dated summary. [publication.py](<../FaheemBE/project/apps/mvp/publication.py#L133>)

4. **Academic policy runner lacks authoritative per-period behavior.** The evaluator picks the latest attempt year’s policy and applies its eligible session orders and thresholds to every historical attempt. The projection is one row per student. There is no definitive supplementary or graduation evaluator, signed decree corpus, or complete annual assessment and enrollment reconciliation. [academic.py](<../FaheemBE/project/apps/mvp/academic.py#L132>)

5. **Some complete journeys are still missing.** There is no privacy-approved interactive claim candidate search, durable unresolved ingestion-review workflow, audited official identity merge/split, terminal re-extraction, scoped Telegram rescan, managed-copy repair, progress chart, student report queue, full generation workflow, or Admin source management. Existing library, private bot, assistance and extractive guides are partial services. [README.md](<../deploy/acceptance/README.md#L14>)

6. **Live release proof remains open.** The current checkout contains no completed official pilot, approved phone provider or Faculty academic policy set, signed full-MVP acceptance, real peak-load report, or independently verified no-resurrection restore. Internal service calls use long-lived bearer tokens over the private HTTP network. Django is implemented, while the approved Core decision in docs/ still specifies Laravel. [compose.yaml](<../deploy/compose.yaml#L107>)

### Missing active requirements

- [FHM-FR-DRV-12](#fhm-fr-drv-12) — Two-Drive reconciliation and safe repair. Source scan, on-demand verification and deletion are separate pieces. No job reconciles all DB references with both Drives or repairs missing/corrupt published copies.
- [FHM-FR-WCH-12](#fhm-fr-wch-12) — Authorized scoped rescan. No scoped recheck/rescan command in the bot. The CLI scan runs all active routes, and pause/resume acts on an existing marks job.
- [FHM-FR-ADM-12](#fhm-fr-adm-12) — Admin source and managed file controls. No Telegram command to inspect/manage source roots, verified copies, publishable priority, replacement files or deletion outcomes.
- [FHM-FR-IDN-04](#fhm-fr-idn-04) — Interactive academic candidate matching. No ranked or constrained candidate selection. Staff-issued claim invitation only starts after external record identification.
- [FR-IDN-01](#fr-idn-01) — Bounded, ranked registration candidates. No candidate list exists. The supervised invitation starts with a record ID already established by staff.
- [FR-IDN-03](#fr-idn-03) — Exact university-ID claim lookup. University ID is used in roster import, with no student-facing exact-ID lookup or safe preview before claiming.
- [FR-REC-10](#fr-rec-10) — Academic progress chart. No chart or comparable progression visualization in API consumers, Web, Telegram or PDF.
- [FR-REC-12](#fr-rec-12) — Audited carried-course override. No year-scoped carried-course override with signer, prior state, reason, constrained activation and audit.
- [FR-DOC-03](#fr-doc-03) — Charts in reports. No report progress/trend chart is rendered.
- [FR-ADM-04](#fr-adm-04) — Role-aware command help. Generic fallback describes student results and profile. No Admin/Super Admin help or permissions-aware command catalogue.
- [FR-ADM-05](#fr-adm-05) — Authorized user listing. No Telegram list-users feature with redaction and pagination.
- [FR-COM-04](#fr-com-04) — Reviewed student study tips. No structured text tip authoring, edit, review and publication path. PDF upload is a different capability.

The functional entries below also identify missing subrequirements within the 175 partial entries, including official identity repair, terminal re-extraction, production parity, model approval and verified recovery.

## Scope and verification

- Scope. The working directory on main at 8cef9460cd41979b514fd8d8bd7a0630fdc82970, including modified and untracked implementation files as present on 30 November 2026. The prior report in docs/ uses the same HEAD but predates those uncommitted files. The current production entry point is project/urls.py. The legacy HTTP/API and Django Admin routes require explicitly enabled debug mode. Older CLI and migration files remain in the repository. I used active MVP routes and services as the release implementation.

- Source precedence. Latest Team decisions govern their marks scope, followed by dated delegated decisions, approved MVP SRS/ADR for the rest of the product, then proposed DSD/ERD/OpenAPI and historical materials. One newer team record is summarized rather than fully transcribed. Marks-only baseline does not narrow the MVP. Web and student Telegram both stay in scope while GAP-13 remains open.

- Conflict treatment. For marks, periodically poll, check modifiedTime then createdTime then content-qualified discovery, and use best-effort provider freshness. Block a document with untrustworthy overall context. Allow independently reliable rows and fall back to current committed grades for omitted or unreliable rows. Store one current grade and durable evidence, and update derived state asynchronously. PostgreSQL and Redis implement the delegated queue decision. Numeric aid examples require Faculty approval.

- Status meanings. Fully implemented refers to the named code behavior at its stated scope, with no material gap found in it. Partially implemented names the current path and what is missing. Missing means no active path meets the named behavior. Unverified means the deliverable is a measurement or operating result for which evidence is absent. Open and superseded statuses are used for ancillary decision and historical rows. Related source IDs can describe overlapping obligations.

- Verification. Django system check passed. All 11 MVP migrations applied, reversed and reapplied on disposable PostgreSQL 17. The 18 Django tests, 3 extraction tests and 2 guide tests passed. Separate synthetic PostgreSQL probes confirmed the component-only no-change behavior and older-source regression. Test setup used generated or checked-in synthetic data. The worker integration test mocks the extractor/Drive, and the separate extractor service suite opens generated PDFs. No live external provider, actual student data, production load, deployed proxy, independent offsite restore or signed pilot was used.

- Source coverage limits. 183 files were inventoried and 138 are byte-distinct. Repeated PDF, Word and Markdown exports share content, and the few Arabic glyphs missing from sequence diagram labels were checked against the written design. The only available record for some Team workshop choices is a range summary, especially Q01–Q14. The named Faheem_v2.zip and its underlying conversation/source evidence are not present. No unseen decision text is inferred.

### Key specifications

- [MVP v2 SRS](<../docs/Faheem_MVP_All_PDFs_v2/01_Faheem_SRS_Requirements.pdf>) · [Business rules](<../docs/Faheem_MVP_All_PDFs_v2/02_Faheem_Business_Rules.pdf>) · [Architecture and TDR](<../docs/Faheem_MVP_All_PDFs_v2/03_Faheem_Architecture_and_TDR.pdf>) · [ERD](<../docs/Faheem_MVP_All_PDFs_v2/04_Faheem_Data_Model_ERD.pdf>) · [Security and release](<../docs/Faheem_MVP_All_PDFs_v2/05_Faheem_Security_Quality_Release.pdf>) · [Sprint backlog](<../docs/Faheem_MVP_All_PDFs_v2/06_Faheem_Sprint_Backlog.pdf>) · [Decisions and open issues](<../docs/Faheem_MVP_All_PDFs_v2/07_Faheem_Decisions_and_Open_Issues.pdf>)
- [DSD-07 traceability](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/07_DSD_Traceability_Matrix.md>) · [DSD-06 contracts and tests](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/06_DSD_Contracts_Tests_Sprints.md>) · [Marks baseline index](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/README_AR.md>) · [Current feature crosswalk](<../deploy/acceptance/features.json>) · [Repository acceptance evidence](<../deploy/acceptance/README.md>) · [Previous audit](<../docs/Faheem Backend Requirements Audit.pdf>)

### Candidate design and actual contracts

- The candidate OpenAPI lists asynchronous job creation, progress and artifact references. Runtime Core asynchronously queues durable work, then the marks worker calls private POST /v1/extract for the corresponding result. The contract still needs ordered progress, correlation, scope-verification evidence and transient/permanent error distinctions. Guide processing uses private POST /v1/guide. [openapi_candidate.yaml](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/03_API_and_Events/openapi_candidate.yaml>) · [server.py](<../services/ingestion/server.py>) · [server.py](<../services/guides/server.py>)
- The candidate SQL separates grade provenance and components. The implemented PostgreSQL schema stores row provenance and the component map on current grade rows, references assessment slots and has a dedicated encrypted-artifact lifecycle. Identity candidates, permanent processing dispositions and independently versioned annual outputs need more than the current schema. The runnable migrations are authoritative for actual constraints. [schema_candidate.sql](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/02_Database_Design/schema_candidate.sql>) · [0002_create_official_marks_workflow.py](<../FaheemBE/project/apps/mvp/migrations/0002_create_official_marks_workflow.py#L11>)
- The eight-row marks RTM groups Ingestion, mark validation, fallback, atomic publication, annual identity, recovery, administrative sends and derived summaries. Those families map to FHM-FR-ING/PUB/ACA/OPS/ADM plus the AC register below. The broader product crosswalk includes 40 features across 13 epics. [Requirement_Decision_Test_Matrix.csv](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/01_Decisions_and_Traceability/Requirement_Decision_Test_Matrix.csv>) · [features.json](<../deploy/acceptance/features.json>)
- Deployment is split into Core web/scheduler/workers, private extraction/guide services, PostgreSQL, Redis and a reverse proxy. Web role grade access is read-only by declared PostgreSQL grants, while the worker role has broad schema privileges. Approval flags default off for official ingestion, claims, official academic reads, policy activation and various content functions. Provisioning a live system also requires approved roots/profiles/evidence, an HTTPS boundary, credentials and live acceptance. [compose.yaml](<../deploy/compose.yaml>) · [permissions.sql](<../deploy/permissions.sql>) · [settings.py](<../FaheemBE/project/project/settings.py#L157>)

### Test evidence limits

- The current CI workflow defines Postgres migration/rollback/test and separate extractor/guide suites. A workflow definition and local suite pass provide repeatable code evidence. An approved staging or CI receipt for the working tree was unavailable.
- Repository release notes record prior synthetic Compose, ACL-boundary, cutover and Arabic PDF extraction checks. This audit independently reran the Python suites and fresh-schema migration cycle, plus two targeted publication probes. Prior checkout notes about Compose and prior schema adoption were treated as recorded evidence and were not rerun.
- No official exam-paper corpus, dated scope/policy authority, live scanner, phone-ownership provider, actual peak workload, restore sign-off, or pilot worksheet with populated results was available. The evidence requirements remain open.

## Detailed findings

## MVP functional requirements (140)

### Faculty Drive and managed storage

Sources [01_Faheem_SRS_Requirements.pdf](<../docs/Faheem_MVP_All_PDFs_v2/01_Faheem_SRS_Requirements.pdf>) · [07_DSD_Traceability_Matrix.md](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/07_DSD_Traceability_Matrix.md>).
Implementation references [drive.py:24](<../FaheemBE/project/apps/mvp/drive.py#L24>) · [drive.py:96](<../FaheemBE/project/apps/mvp/drive.py#L96>) · [migrations/0002_create_official_marks_workflow.py:27](<../FaheemBE/project/apps/mvp/migrations/0002_create_official_marks_workflow.py#L27>).

<a id="fhm-fr-drv-01"></a>

#### FHM-FR-DRV-01 — Configure read-only Faculty Drive

**Fully implemented.** Distinct Faculty service-account slot uses drive.readonly and checks configured root placement. Live IDs and consent remain an acceptance prerequisite.

<a id="fhm-fr-drv-02"></a>

#### FHM-FR-DRV-02 — Separate Platform Managed Drive

**Fully implemented.** Managed credentials are separately scoped and checked against Faculty email, with a configured managed folder and ACL allowlist.

<a id="fhm-fr-drv-03"></a>

#### FHM-FR-DRV-03 — Link official origin and managed copy

**Fully implemented.** Marks and materials persist managed provider IDs linked to exact source revisions and verify ACL, parent, size and digest before use.

<a id="fhm-fr-drv-04"></a>

#### FHM-FR-DRV-04 — Calendar-year marks storage

**Partially implemented.** DB roots/revisions are tied to Academic Year independently of Study Year. Managed Drive uses one destination folder and snapshot filenames, without the specified calendar-year hierarchy.

<a id="fhm-fr-drv-05"></a>

#### FHM-FR-DRV-05 — Persistent provider references

**Partially implemented.** Active code persists source/provider ID, parent, root, name, and managed-copy ID. It omits full provider path/view-link references present only in the legacy index.

<a id="fhm-fr-drv-06"></a>

#### FHM-FR-DRV-06 — Source/managed placement boundaries

**Partially implemented.** Checks authorized root ancestry and optional Shared Drive ID, plus explicit managed parent/ACL. Move out of the root can remain unavailable indefinitely, and managed placement is folder-only.

<a id="fhm-fr-drv-07"></a>

#### FHM-FR-DRV-07 — Verified copy before publication

**Partially implemented.** Marks and content stage a provider copy with verified ACL and digest before publication. No owned official source download flow for marks and no automatic repair of a bad copy.

<a id="fhm-fr-drv-08"></a>

#### FHM-FR-DRV-08 — Preserve published marks after source removal

**Fully implemented.** A trashed source is ineligible for new publication, but existing grades and provenance remain. Confirmed provider scenarios require external verification.

<a id="fhm-fr-drv-09"></a>

#### FHM-FR-DRV-09 — Revoke and remove superseded copies

**Partially implemented.** DB revokes prior managed copies on publication and a guarded cleanup job trashes them. Permanent/provider-side removal, unchanged-row snapshot minimization and backup expiry enforcement are missing.

<a id="fhm-fr-drv-10"></a>

#### FHM-FR-DRV-10 — Archive by academic year and revision

**Partially implemented.** The data model supports years and teaching revisions. There is no formal archive lifecycle, archive/current distinction or approved archive completeness check.

<a id="fhm-fr-drv-11"></a>

#### FHM-FR-DRV-11 — Managed link availability probes

**Partially implemented.** Content download checks managed ACL, hash and availability and returns a controlled failure. No scheduled probes or scoped Admin alerts covering every managed copy.

<a id="fhm-fr-drv-12"></a>

#### FHM-FR-DRV-12 — Two-Drive reconciliation and safe repair

**Missing.** Source scan, on-demand verification and deletion are separate pieces. No job reconciles all DB references with both Drives or repairs missing/corrupt published copies.


### Drive discovery and reconciliation

Sources [01_Faheem_SRS_Requirements.pdf](<../docs/Faheem_MVP_All_PDFs_v2/01_Faheem_SRS_Requirements.pdf>) · [07_DSD_Traceability_Matrix.md](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/07_DSD_Traceability_Matrix.md>).
Implementation references [drive.py:171](<../FaheemBE/project/apps/mvp/drive.py#L171>) · [drive.py:239](<../FaheemBE/project/apps/mvp/drive.py#L239>) · [operations.py:51](<../FaheemBE/project/apps/mvp/operations.py#L51>) · [management/commands/mvp.py:47](<../FaheemBE/project/apps/mvp/management/commands/mvp.py#L47>).

<a id="fhm-fr-wch-01"></a>

#### FHM-FR-WCH-01 — Initial recursive indexing

**Fully implemented.** Scheduled scan starts at each enabled approved root and recursively enumerates existing PDFs in paged batches.

<a id="fhm-fr-wch-02"></a>

#### FHM-FR-WCH-02 — Automatic Drive changes

**Partially implemented.** Poll detects new versions, metadata, renames, trashed sources and some movement. Missing or moved items may remain unavailable indefinitely and block eligible processing.

<a id="fhm-fr-wch-03"></a>

#### FHM-FR-WCH-03 — Durable scan checkpoint

**Fully implemented.** Active run persists pending folder list and page token; expired token restarts current folder. Marks use polling under Q83/Q115.

<a id="fhm-fr-wch-04"></a>

#### FHM-FR-WCH-04 — Periodic scan and reconciliation recovery

**Fully implemented.** The scheduler resumes an active run and starts a full scope scan after completion. It checks unseen files by provider metadata.

<a id="fhm-fr-wch-05"></a>

#### FHM-FR-WCH-05 — Filter authorized scope and type

**Partially implemented.** Ancestor and optional Shared Drive ID checks plus exact PDF MIME and signature exist. No durable safe disposition for unsupported/moved sources.

<a id="fhm-fr-wch-06"></a>

#### FHM-FR-WCH-06 — Route marks, corrections and teaching

**Partially implemented.** Marks and configured teaching roots route separately. A replacement is inferred from scope and priority, without explicit correction/objection or unknown-document classification.

<a id="fhm-fr-wch-07"></a>

#### FHM-FR-WCH-07 — Separate bytes from metadata changes

**Fully implemented.** Per-file digest and provider-version observations distinguish repeat content and metadata ordering; stable source snapshots back extraction.

<a id="fhm-fr-wch-08"></a>

#### FHM-FR-WCH-08 — Pagination, limits and backoff

**Partially implemented.** File list pages persist and resume, managed permissions fail closed on unhandled pages, and network timeouts are set. Per-root quota/backoff and robust large/restarted scans lack proof.

<a id="fhm-fr-wch-09"></a>

#### FHM-FR-WCH-09 — Supersede a moving source

**Partially implemented.** Worker checks version/placement before and after extraction and locks local source priority at publication. A newer external competitor unseen by the scan is not refreshed before commit.

<a id="fhm-fr-wch-10"></a>

#### FHM-FR-WCH-10 — Expose sync state

**Partially implemented.** DB stores run progress and completion, and /health and /operation show aggregates and job summaries. Missing per-root latest error, lag and copy/source detail.

<a id="fhm-fr-wch-11"></a>

#### FHM-FR-WCH-11 — Long outage recovery

**Partially implemented.** Persisted scan resumes on the next poll and completed scans are tracked. Missing per-root pause/resume, bounded error-specific backoff, recovery notification and durable last failure.

<a id="fhm-fr-wch-12"></a>

#### FHM-FR-WCH-12 — Authorized scoped rescan

**Missing.** No scoped recheck/rescan command in the bot. The CLI scan runs all active routes, and pause/resume acts on an existing marks job.

<a id="fhm-fr-wch-13"></a>

#### FHM-FR-WCH-13 — Reconcile missed work

**Partially implemented.** Periodic full polling reconstructs pending jobs from PostgreSQL. Stuck/deferred roots can remain blocked, and missed wrong-state moves or lost managed copies lack coverage.

<a id="fhm-fr-wch-14"></a>

#### FHM-FR-WCH-14 — Sanitized sync audit

**Partially implemented.** Job IDs, observations and redacted warnings exist. No structured per-scan trajectory with safely classified errors and retention.


### Official extraction and evidence

Sources [01_Faheem_SRS_Requirements.pdf](<../docs/Faheem_MVP_All_PDFs_v2/01_Faheem_SRS_Requirements.pdf>) · [07_DSD_Traceability_Matrix.md](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/07_DSD_Traceability_Matrix.md>).
Implementation references [ingestion.py:28](<../FaheemBE/project/apps/mvp/ingestion.py#L28>) · [publication.py:60](<../FaheemBE/project/apps/mvp/publication.py#L60>) · [services/ingestion/extractor.py:25](<../services/ingestion/extractor.py#L25>) · [tests/test_publication.py:85](<../FaheemBE/project/apps/mvp/tests/test_publication.py#L85>).

<a id="fhm-fr-ing-01"></a>

#### FHM-FR-ING-01 — Create a scoped extraction task

**Fully implemented.** Core creates UUID job/attempt with source revision, observation, scope and parser profile and hands it to the marks worker.

<a id="fhm-fr-ing-02"></a>

#### FHM-FR-ING-02 — Acquire and check a PDF snapshot

**Fully implemented.** Drive client bounds size; observer checks signature, provider checksums when present and length. Worker rereads and SHA-256 verifies the exact snapshot. Official intake malware policy is separately incomplete.

<a id="fhm-fr-ing-03"></a>

#### FHM-FR-ING-03 — Extract PDF context and table marks

**Partially implemented.** Position-based PDF words and required headings support exam number, name, official final, components and page references. Official layout corpus and Arabic variation coverage are missing.

<a id="fhm-fr-ing-04"></a>

#### FHM-FR-ING-04 — Recognize approved layouts

**Partially implemented.** Versioned parser profiles enforce per-page rectangles, exact headers and no guessed final column. One fixed-layout profile per root, no multi-layout classification or supported official corpus.

<a id="fhm-fr-ing-05"></a>

#### FHM-FR-ING-05 — Bind source context to official scope

**Partially implemented.** Root preassigns course/year/session and extractor checks profile text. No runtime validation that the profile’s expected text belongs to that exact slot or official evidence.

<a id="fhm-fr-ing-06"></a>

#### FHM-FR-ING-06 — Resolve rows from verified annual identity

**Partially implemented.** Core matches annual roster number plus normalized name and drops ambiguity. No review queue, evidence-backed new-record resolution from official rows or merge/split flow.

<a id="fhm-fr-ing-07"></a>

#### FHM-FR-ING-07 — Resolve canonical course

**Partially implemented.** Stable course IDs and registered root/scope link extraction to the catalogue. No PDF named-course alias resolution and independent mismatch check against the canonical scope.

<a id="fhm-fr-ing-08"></a>

#### FHM-FR-ING-08 — Validate marks and row conflicts

**Partially implemented.** Zero, integer range, blanks, absences, unreadable cells and duplicate conflicts are handled. Invalid identity rows disappear without a retained disposition, and malformed manifest rows can retry the whole job.

<a id="fhm-fr-ing-09"></a>

#### FHM-FR-ING-09 — Document-level validation summary

**Partially implemented.** All pages must meet context; Core publishes only after context and row resolution and stores counts. No complete expected layout/row coverage proof, selected cause breakdown or durable rejected-row evidence.

<a id="fhm-fr-ing-10"></a>

#### FHM-FR-ING-10 — Reject unsafe document context

**Fully implemented.** Any page context mismatch blocks the document. Under Q35–Q42 and Q58–Q68 eligible rows may survive independent row failures.

<a id="fhm-fr-ing-11"></a>

#### FHM-FR-ING-11 — Separate student content from Faculty marks

**Fully implemented.** Marks require approved Drive roots and parser jobs. Telegram PDF input is contribution-only and published through review/scanner/copy workflow.

<a id="fhm-fr-ing-12"></a>

#### FHM-FR-ING-12 — Correction extraction and supersession

**Partially implemented.** A replacement reuses the full-document parser and metadata priority; previous committed results supply fallback. No labelled objections path, profile-bound independent scope check or formal correction evidence review.

<a id="fhm-fr-ing-13"></a>

#### FHM-FR-ING-13 — Versioned structured result without direct official writes

**Fully implemented.** Private extraction HTTP returns a versioned manifest, and Core encrypts, verifies and persists the artifact. The extractor has no database write channel.

<a id="fhm-fr-ing-14"></a>

#### FHM-FR-ING-14 — Structured safe extraction errors

**Partially implemented.** Service and Core gate invalid inputs, log safe messages, and distinguish blocked/superseded from retry states. Broad exceptions collapse permanent, transient and unknown issues into retry, with no stage-aware catalogue.

<a id="fhm-fr-ing-15"></a>

#### FHM-FR-ING-15 — Route Faculty PDFs into teaching owner

**Fully implemented.** Separate root classification leads to a distinct verified-copy and teaching publication path without grade writes.

<a id="fhm-fr-ing-16"></a>

#### FHM-FR-ING-16 — Governed source/copy handoff

**Partially implemented.** Sources and verified copies are linked with safety checks. Managed-copy outages and orphan repair, verification cadence and provider lifecycle are incomplete.

<a id="fhm-fr-ing-17"></a>

#### FHM-FR-ING-17 — Multi-page extraction and row identity

**Fully implemented.** Every page is validated, rows carry page/row locations, and Core deduplicates or isolates competing rows before write. Layout portfolio and provider proof are still separate gate items.

<a id="fhm-fr-ing-18"></a>

#### FHM-FR-ING-18 — Versioned progress and terminal coordination

**Partially implemented.** Attempt, lease and terminal manifest digest prevent stale acceptance. No asynchronous progress contract, consumer sequence handling beyond start, or per-stage display.

<a id="fhm-fr-ing-19"></a>

#### FHM-FR-ING-19 — Retry work safely after transient failures

**Partially implemented.** Bounded retries and locking/version fences protect official state. No validated artifact checkpoint reuse or explicit unknown outcome reconciliation before all external side effects.

<a id="fhm-fr-ing-20"></a>

#### FHM-FR-ING-20 — Pause, resume and long-running backoff

**Partially implemented.** Authorized pause/resume creates attempt fences and retries alert after five failures. No stage resume checkpoint, typed permanent failure escalation or full operation lifecycle audit.

<a id="fhm-fr-ing-21"></a>

#### FHM-FR-ING-21 — Isolate grade reads from extraction failure

**Fully implemented.** Private standalone extractor owns no DB, and result reads query committed values independently. Failover measurements are a separate gate.

<a id="fhm-fr-ing-22"></a>

#### FHM-FR-ING-22 — Retain durable provenance and evidence

**Partially implemented.** Current grades retain source revision, page/row and evidence digest. Rejected and fallback row decisions are not durable, and the manifest can be removed while supporting active grades.


### Publication and corrections

Sources [01_Faheem_SRS_Requirements.pdf](<../docs/Faheem_MVP_All_PDFs_v2/01_Faheem_SRS_Requirements.pdf>) · [07_DSD_Traceability_Matrix.md](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/07_DSD_Traceability_Matrix.md>).
Implementation references [publication.py:108](<../FaheemBE/project/apps/mvp/publication.py#L108>) · [ingestion.py:147](<../FaheemBE/project/apps/mvp/ingestion.py#L147>) · [migrations/0002_create_official_marks_workflow.py:11](<../FaheemBE/project/apps/mvp/migrations/0002_create_official_marks_workflow.py#L11>) · [tests/test_publication.py:85](<../FaheemBE/project/apps/mvp/tests/test_publication.py#L85>).

<a id="fhm-fr-pub-01"></a>

#### FHM-FR-PUB-01 — Core final publication authority

**Partially implemented.** Core alone writes grades through scope/attempt/version gates and locked annual identity resolution. Profile-to-scope validation, complete evidence and latest provider-candidate recheck are incomplete.

<a id="fhm-fr-pub-02"></a>

#### FHM-FR-PUB-02 — Automatic official publication

**Partially implemented.** Scanner → queued Core job → private extractor → verified copy → locked publish is wired and exercised with synthetic inputs. Live official corpus/Drive approval and pre-commit source safeguards are incomplete.

<a id="fhm-fr-pub-03"></a>

#### FHM-FR-PUB-03 — Atomic PostgreSQL publication

**Fully implemented.** Current grade, provenance, scope version, projection invalidation and outbox write in one transaction. Verified roster identities are inputs, and a real PostgreSQL concurrency test passed.

<a id="fhm-fr-pub-04"></a>

#### FHM-FR-PUB-04 — Publish independently of year-end calculation

**Fully implemented.** Marks commit with async invalidation and pending state. Academic rule approval and stale presentation are separate requirements.

<a id="fhm-fr-pub-05"></a>

#### FHM-FR-PUB-05 — Current-only corrections and cleanup

**Partially implemented.** No historical current-grade table; changed finals apply in place and previous fallbacks retain provenance. Superseded raw files can still contain old values, and provider/backup cleanup lacks complete enforcement.

<a id="fhm-fr-pub-06"></a>

#### FHM-FR-PUB-06 — Independent exam sessions

**Fully implemented.** Publication scope uses course, calendar year and session with an assessment-slot foreign key, and each scope has independent grades/version.

<a id="fhm-fr-pub-07"></a>

#### FHM-FR-PUB-07 — Select and recheck preferred correction

**Partially implemented.** Ranks by modified time, created time and content-qualified sequence. Core rechecks local winner and the selected file’s remote metadata, with no refresh of other live candidates before commit.

<a id="fhm-fr-pub-08"></a>

#### FHM-FR-PUB-08 — Retain last valid results on source/copy failure

**Partially implemented.** Transient preferred source and failed context do not directly mutate marks. Invalid preferred observations are later excluded, making an older source eligible without a general committed-priority floor.

<a id="fhm-fr-pub-09"></a>

#### FHM-FR-PUB-09 — Prevent duplicate publication effects

**Fully implemented.** Scope row lock, expected version, attempt/manifest fences, unique versions and canonical effective-set fingerprint suppress duplicate commits in tested paths.

<a id="fhm-fr-pub-10"></a>

#### FHM-FR-PUB-10 — Refresh all dependent data

**Partially implemented.** Durable event drives guarded academic recomputation and rank/report queries read live data. Complete dependent search/report freshness contracts and verified policy coverage remain open.

<a id="fhm-fr-pub-11"></a>

#### FHM-FR-PUB-11 — Telegram publication recovery

**Partially implemented.** Operations scope exposes individual job state/counts with pause/resume. No pending/rejected queue with source evidence, scoped rescan or terminal reprocess.

<a id="fhm-fr-pub-12"></a>

#### FHM-FR-PUB-12 — Constrain official grade writes

**Fully implemented.** Production routes exclude direct CRUD, contributions cannot form a marks job, web DB role lacks grade writes, and the extractor has no database role.


### Academic catalogue and calculations

Sources [01_Faheem_SRS_Requirements.pdf](<../docs/Faheem_MVP_All_PDFs_v2/01_Faheem_SRS_Requirements.pdf>) · [07_DSD_Traceability_Matrix.md](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/07_DSD_Traceability_Matrix.md>).
Implementation references [academic.py:89](<../FaheemBE/project/apps/mvp/academic.py#L89>) · [reference.py:53](<../FaheemBE/project/apps/mvp/reference.py#L53>) · [migrations/0004_create_academic_policies.py:11](<../FaheemBE/project/apps/mvp/migrations/0004_create_academic_policies.py#L11>) · [tests/test_academic.py:12](<../FaheemBE/project/apps/mvp/tests/test_academic.py#L12>).

<a id="fhm-fr-aca-01"></a>

#### FHM-FR-ACA-01 — Global original Study Year

**Fully implemented.** Course requires one global Study Year FK independent of calendar years, and repeat imports reject a conflicting original year.

<a id="fhm-fr-aca-02"></a>

#### FHM-FR-ACA-02 — Stable Course across offerings

**Fully implemented.** Canonical code/ID, aliases and calendar offerings use one normalized course identity. The repeat-offering test passed.

<a id="fhm-fr-aca-03"></a>

#### FHM-FR-ACA-03 — Per-session official marks

**Fully implemented.** Assessment slot and session year are enforced by FKs, and owned results show separate official marks per scope.

<a id="fhm-fr-aca-04"></a>

#### FHM-FR-ACA-04 — Latest eligible attempt

**Partially implemented.** Selects first eligible row from descending calendar year and session order, never maximum. The latest year’s policy is applied to all historical attempts, and full official eligibility is unresolved.

<a id="fhm-fr-aca-05"></a>

#### FHM-FR-ACA-05 — Outstanding courses across history

**Partially implemented.** Eligible courses are deduplicated and failures identified across marks. Definitive carry semantics, policy intervals and student-visible explanation are incomplete.

<a id="fhm-fr-aca-06"></a>

#### FHM-FR-ACA-06 — Average by original Study Year

**Partially implemented.** Simple mean uses eligible passed rows including repeats in their original year. Applicable policy per historical year and full student presentation are missing.

<a id="fhm-fr-aca-07"></a>

#### FHM-FR-ACA-07 — One eligible course per cumulative mean

**Partially implemented.** Canonical course dedupe and simple two-decimal means are implemented. Authoritative historical eligibility and complete input reconciliation are open.

<a id="fhm-fr-aca-08"></a>

#### FHM-FR-ACA-08 — Assistance preserves numeric mark

**Fully implemented.** Evaluated assistance mutates only outcome, leaves its numeric mark, and uses that mark in accepted averages. The synthetic case passed.

<a id="fhm-fr-aca-09"></a>

#### FHM-FR-ACA-09 — Year-end-only final evaluation

**Partially implemented.** Requires an evidenced completion input and checks curriculum/attempts before assistance or promotion. Faculty input reconciliation and independently versioned year-end outcomes are incomplete.

<a id="fhm-fr-aca-10"></a>

#### FHM-FR-ACA-10 — Versioned evidence-bound policies

**Partially implemented.** Policy rows carry authority, activation actor and interval; overlap is blocked. Official policies and supported decree/supplementary/graduation schemas are missing.

<a id="fhm-fr-aca-11"></a>

#### FHM-FR-ACA-11 — Telegram policy management

**Partially implemented.** Staff can activate a matching staged policy. Staging is CLI-only and Telegram has no policy browse, draft, review, compare or impact workflow.

<a id="fhm-fr-aca-12"></a>

#### FHM-FR-ACA-12 — End-of-year outcome taxonomy

**Partially implemented.** Pass/promoted/fail/pending and assisted course outcome exist. Supplementary qualification, graduation and exceptions are absent.

<a id="fhm-fr-aca-13"></a>

#### FHM-FR-ACA-13 — Recompute after correction

**Partially implemented.** Marks update invalidates projection in the main transaction and an outbox consumer refreshes it using an input version. Complete recalculation across curriculum/roster/reference changes and period rules is missing.

<a id="fhm-fr-aca-14"></a>

#### FHM-FR-ACA-14 — No eligible-course average

**Fully implemented.** An empty eligible set yields null for cumulative and all empty original-year averages, with no synthetic zero.

<a id="fhm-fr-aca-15"></a>

#### FHM-FR-ACA-15 — Decree scope and dates

**Partially implemented.** Policies have an approval ref and year window. Authority/source/precedence for actual decrees and academic special cases are still unverified.


### Educational content and contributions

Sources [01_Faheem_SRS_Requirements.pdf](<../docs/Faheem_MVP_All_PDFs_v2/01_Faheem_SRS_Requirements.pdf>) · [07_DSD_Traceability_Matrix.md](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/07_DSD_Traceability_Matrix.md>).
Implementation references [content.py:25](<../FaheemBE/project/apps/mvp/content.py#L25>) · [content.py:75](<../FaheemBE/project/apps/mvp/content.py#L75>) · [content.py:152](<../FaheemBE/project/apps/mvp/content.py#L152>) · [telegram.py:185](<../FaheemBE/project/apps/mvp/telegram.py#L185>).

<a id="fhm-fr-con-01"></a>

#### FHM-FR-CON-01 — Publish eligible Faculty teaching PDFs automatically

**Partially implemented.** Scheduler hashes a Faculty snapshot, verifies placement, stages a verified managed copy and creates a searchable row. Full PDF readability/safety policy, archival lifecycle and actual Drive evidence remain open.

<a id="fhm-fr-con-02"></a>

#### FHM-FR-CON-02 — Verify managed copy with provenance

**Fully implemented.** Faculty materials use a separate managed Drive identity and a digest/ACL-verified copy linked to the exact Faculty source revision.

<a id="fhm-fr-con-03"></a>

#### FHM-FR-CON-03 — Teaching versions and archives

**Partially implemented.** Multiple source revisions remain associated with course/year and can be filtered. No explicit active/latest versus archived revision or formal archive workflow.

<a id="fhm-fr-con-04"></a>

#### FHM-FR-CON-04 — Lecture indexing and browse

**Partially implemented.** Stable course/year/category/source cards, normalized text, pagination and verified download exist. Complete browse tree, preview and parity are missing.

<a id="fhm-fr-con-05"></a>

#### FHM-FR-CON-05 — Student contribution to human Admin

**Partially implemented.** Only a bound student private Telegram PDF creates a pending row. No moderator intake queue, acknowledgement to admins or student status tracking beyond submission reference.

<a id="fhm-fr-con-06"></a>

#### FHM-FR-CON-06 — Moderation and publication

**Partially implemented.** Scoped approve/reject, digest-matched scanner and verified copy gate publication. Approved scanner/rights evidence, durable scanner outcome and reviewer listing are incomplete.

<a id="fhm-fr-con-07"></a>

#### FHM-FR-CON-07 — Reviewed summaries and attachments

**Partially implemented.** PDF submissions are all published as summary category with source class. Text note/tip and differentiated governed catalogue types are absent.

<a id="fhm-fr-con-08"></a>

#### FHM-FR-CON-08 — Software library

**Partially implemented.** Scoped curation accepts allowlisted HTTPS software URLs by course. Descriptions remain blank and dedicated structured discovery/withdrawal are missing.

<a id="fhm-fr-con-09"></a>

#### FHM-FR-CON-09 — Course-specific Zanqa

**Partially implemented.** Approved materials and a dedicated course view are wired across Web and Telegram. Rich reviewed resource taxonomy/reordering and complete access flows are absent.

<a id="fhm-fr-con-10"></a>

#### FHM-FR-CON-10 — Reports, takedown and copies

**Partially implemented.** Staff withdrawal atomically unlists material and invalidates linked guide output. User report intake, resource revocation, permanent provider removal and restore verification are missing.


### Zanqa guides and AI safeguards

Sources [01_Faheem_SRS_Requirements.pdf](<../docs/Faheem_MVP_All_PDFs_v2/01_Faheem_SRS_Requirements.pdf>) · [07_DSD_Traceability_Matrix.md](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/07_DSD_Traceability_Matrix.md>).
Implementation references [content.py:199](<../FaheemBE/project/apps/mvp/content.py#L199>) · [services/guides/server.py:10](<../services/guides/server.py#L10>) · [tests/test_content.py:15](<../FaheemBE/project/apps/mvp/tests/test_content.py#L15>).

<a id="fhm-fr-ai-01"></a>

#### FHM-FR-AI-01 — Request a Zanqa guide

**Partially implemented.** Bound account can submit course/topic by API, Web or Telegram and track a queued or fallback result. The private worker returns excerpt selection, and the approved generative guide workflow is absent.

<a id="fhm-fr-ai-02"></a>

#### FHM-FR-AI-02 — Retrieve only eligible published sources

**Partially implemented.** Pinned material IDs are restricted to course, approved excerpt and current eligibility. Exam/session, syllabus relevance, full rights eligibility and retrieval quality are incomplete.

<a id="fhm-fr-ai-03"></a>

#### FHM-FR-AI-03 — Grounded Arabic generation with citations

**Partially implemented.** Arabic-friendly quote selection returns checked source IDs/digests. No generated study plan, synthesis, exam-oriented structure or AI/manual labelling across all channels.

<a id="fhm-fr-ai-04"></a>

#### FHM-FR-AI-04 — Isolate inference from publication

**Fully implemented.** Separate private guide container has no database network or official write ability. Core validates and persists responses.

<a id="fhm-fr-ai-05"></a>

#### FHM-FR-AI-05 — Guide quality and source validation

**Partially implemented.** Core verifies verbatim quotes and digest, and the worker abstains if no keyword match. No Arabic evaluation corpus, relevance/coverage threshold or generated-claim verification.

<a id="fhm-fr-ai-06"></a>

#### FHM-FR-AI-06 — Document instruction resistance

**Partially implemented.** An extractive, tool-free service processes approved excerpts as text. A future model prompt/data boundary and required adversarial evaluation are absent.

<a id="fhm-fr-ai-07"></a>

#### FHM-FR-AI-07 — Protect private data sent to inference

**Partially implemented.** Only topic and approved excerpts reach the worker, not account IDs/marks; basic PII regex and no HTTP request logs exist. Free-form topic and excerpt redaction and retention governance are incomplete.

<a id="fhm-fr-ai-08"></a>

#### FHM-FR-AI-08 — Trace AI operation and inputs

**Partially implemented.** Request, source IDs, model version and terminal state persist. No input/prompt version, timings, costs, error reasons or full audit evidence.

<a id="fhm-fr-ai-09"></a>

#### FHM-FR-AI-09 — Source-only fallback

**Fully implemented.** No approved input, disabled generation, invalid response or service error yields current eligible source links via status/detail without publishing unsupported prose.

<a id="fhm-fr-ai-10"></a>

#### FHM-FR-AI-10 — Budget and abuse controls

**Partially implemented.** Five requests per account/day, eight bounded excerpts, queue isolation and timeouts exist. No model spend/CPU accounting, policy-configurable quota or user-tier budgets.

<a id="fhm-fr-ai-11"></a>

#### FHM-FR-AI-11 — Withdraw or refresh stale guides

**Partially implemented.** Withdrawal deletes stored guide output and reads revalidate source eligibility. New/superseded revisions do not automatically invalidate/regenerate otherwise eligible guides, and no refresh job exists.


### Telegram administration

Sources [01_Faheem_SRS_Requirements.pdf](<../docs/Faheem_MVP_All_PDFs_v2/01_Faheem_SRS_Requirements.pdf>) · [07_DSD_Traceability_Matrix.md](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/07_DSD_Traceability_Matrix.md>).
Implementation references [admin_access.py:12](<../FaheemBE/project/apps/mvp/admin_access.py#L12>) · [telegram.py:51](<../FaheemBE/project/apps/mvp/telegram.py#L51>) · [telegram.py:185](<../FaheemBE/project/apps/mvp/telegram.py#L185>) · [operations.py:120](<../FaheemBE/project/apps/mvp/operations.py#L120>).

<a id="fhm-fr-adm-01"></a>

#### FHM-FR-ADM-01 — Trusted Telegram administrator identity

**Fully implemented.** Validated private update sender, required configured webhook secret, unique Telegram ID and explicit enrolled role protect Admin commands.

<a id="fhm-fr-adm-02"></a>

#### FHM-FR-ADM-02 — Super Admin and scoped Admin roles

**Fully implemented.** Server checks each implemented privileged action and limits grants/disable to an active Super Admin. Complete operator feature coverage has separate findings.

<a id="fhm-fr-adm-03"></a>

#### FHM-FR-ADM-03 — Add, scope and disable Admins

**Fully implemented.** Super Admin /admin verifies target/scope, prevents replacing Super Admin, and records the privilege change.

<a id="fhm-fr-adm-04"></a>

#### FHM-FR-ADM-04 — Moderate contributions in Telegram

**Partially implemented.** Scoped approve/reject and withdrawal actions with evidence exist. No moderator list/detail/preview or intake notification leading to decision.

<a id="fhm-fr-adm-05"></a>

#### FHM-FR-ADM-05 — Activate approved academic policy

**Partially implemented.** Scoped Telegram activation requires the staged authority ref and emits recomputation. No signed Faculty policy corpus, policy preview/review or role separation for approval.

<a id="fhm-fr-adm-06"></a>

#### FHM-FR-ADM-06 — Inspect ingestion status

**Partially implemented.** Scoped commands expose job UUID state, reason and summary plus aggregate health. Missing per-stage timeline, source/version/revision and downloadable redacted evidence.

<a id="fhm-fr-adm-07"></a>

#### FHM-FR-ADM-07 — Restart and recheck safely

**Partially implemented.** Pause/resume validates reason and fences prior attempts. Scope rescan and preserved/reconciled terminal reprocessing are missing.

<a id="fhm-fr-adm-08"></a>

#### FHM-FR-ADM-08 — Sanitized restricted alerts

**Partially implemented.** Registrations, zero reliable correction rows and five retries produce sanitized recipient-scoped events; sends aggregate and are auditable. Broader outage/copy/access alerts and a status discovery UI are missing.

<a id="fhm-fr-adm-09"></a>

#### FHM-FR-ADM-09 — Admin audit and retention

**Partially implemented.** Operator actions write audit entries and sensitive Telegram delivery payloads are cleared. No scoped audit read flow or complete policy-aligned expiry.

<a id="fhm-fr-adm-10"></a>

#### FHM-FR-ADM-10 — Recover the Super Admin

**Partially implemented.** Two enrolled independent active approvers can atomically rotate an existing recovery request. No supported enrollment or recovery initiation journey or approved lost-approver procedure.

<a id="fhm-fr-adm-11"></a>

#### FHM-FR-ADM-11 — Reject unknown or unauthorized bot actions

**Fully implemented.** Unknown text receives safe guidance, unsupported update types are ignored, rejected privileged inputs receive a generic message, and unsupported document commands cannot publish.

<a id="fhm-fr-adm-12"></a>

#### FHM-FR-ADM-12 — Admin source and managed file controls

**Missing.** No Telegram command to inspect/manage source roots, verified copies, publishable priority, replacement files or deletion outcomes.


### Operations and recovery

Sources [01_Faheem_SRS_Requirements.pdf](<../docs/Faheem_MVP_All_PDFs_v2/01_Faheem_SRS_Requirements.pdf>) · [07_DSD_Traceability_Matrix.md](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/07_DSD_Traceability_Matrix.md>).
Implementation references [operations.py:29](<../FaheemBE/project/apps/mvp/operations.py#L29>) · [management/commands/mvp.py:47](<../FaheemBE/project/apps/mvp/management/commands/mvp.py#L47>) · [FaheemBE/project/project/settings.py:152](<../FaheemBE/project/project/settings.py#L152>) · [deploy/compose.yaml:1](<../deploy/compose.yaml#L1>).

<a id="fhm-fr-ops-01"></a>

#### FHM-FR-OPS-01 — Correlate long-running operations

**Partially implemented.** Jobs/attempts and guide IDs are durable, and Telegram event/notification IDs persist. No shared operation envelope across teaching, guides, policy, sync and recovery work.

<a id="fhm-fr-ops-02"></a>

#### FHM-FR-OPS-02 — Durable transactional outbox

**Fully implemented.** PostgreSQL outbox is written with grade publication and role-specific events. Consumers transactionally record receipts and apply internal effects.

<a id="fhm-fr-ops-03"></a>

#### FHM-FR-OPS-03 — Durable truth and async task transport

**Fully implemented.** PostgreSQL persists recoverable work, Redis transports marks/guides, and Compose starts workers. Q200 supersedes the old Laravel database queue for marks. Priority aging is assessed separately.

<a id="fhm-fr-ops-04"></a>

#### FHM-FR-OPS-04 — Deduplicate internal effects

**Fully implemented.** Scoped outbox keys, consumer receipt uniqueness and transactional locked delivery prevent replay of handled internal effects. Unknown provider-side effects have their own controls.

<a id="fhm-fr-ops-05"></a>

#### FHM-FR-OPS-05 — Unknown commit reconciliation

**Partially implemented.** Attempt terminal state/digest, expected version and durable publication receipt avoid duplicate application. No operator-facing reconciliation by correlation ID or provider-side evidence across all operations.

<a id="fhm-fr-ops-06"></a>

#### FHM-FR-OPS-06 — Resume after interruption

**Partially implemented.** Expired leases, persistent scan cursor and periodic enqueue recover pending work. No artifact-stage checkpoint reuse, universal recovery or real multi-service failure drill.

<a id="fhm-fr-ops-07"></a>

#### FHM-FR-OPS-07 — Bounded retries and escalation

**Partially implemented.** Marks backoff/jitter tops out at 15 minutes and alerts at five; Admin can pause. Error types, all-worker retry policy and operational evidence are incomplete.

<a id="fhm-fr-ops-08"></a>

#### FHM-FR-OPS-08 — Order operation status changes

**Partially implemented.** Current attempt, lease, start sequence and terminal checks fence old results. No monotonic progress callback handling or transition validation beyond those paths.

<a id="fhm-fr-ops-09"></a>

#### FHM-FR-OPS-09 — Separate guide service

**Fully implemented.** Separate container/resources and authenticated REST contract isolate guide processing. Approved generation itself remains partial.

<a id="fhm-fr-ops-10"></a>

#### FHM-FR-OPS-10 — Separate extraction service

**Fully implemented.** Extractor is a separate bounded service with no DB path. Core handles official commits and uses the extractor over a private HTTP contract.

<a id="fhm-fr-ops-11"></a>

#### FHM-FR-OPS-11 — Operational monitoring

**Partially implemented.** Readiness, oldest outbox, queue depth, last scan and counts are exposed. No telemetry stack, per-stage/exported metrics, structured trace correlation or operational SLO alert drills.

<a id="fhm-fr-ops-12"></a>

#### FHM-FR-OPS-12 — Container deployment and isolation

**Partially implemented.** Compose defines PostgreSQL, Redis, web, Nginx, workers and constrained private services. TLS depends on external proxy; production topology, image promotion, resource contention and rollout remain unverified.

<a id="fhm-fr-ops-13"></a>

#### FHM-FR-OPS-13 — Encrypted external backups

**Partially implemented.** Script creates encrypted DB and artifact archives with checksums. Scheduling, completed offsite transfer, 30-day lifecycle and recovery drill are manual or unproven.

<a id="fhm-fr-ops-14"></a>

#### FHM-FR-OPS-14 — Recovery hold and reconciliation

**Partially implemented.** Read/write intake and normal workers are gated; HMAC checkpoint detects changes to core grades and withdrawals. No automated reconciliation, durable independent evidence ingestion or no-resurrection full restore drill.

<a id="fhm-fr-ops-15"></a>

#### FHM-FR-OPS-15 — Redacted operational/security logs

**Partially implemented.** Structured DB audit, safe exception messages and selected 30-day TTLs exist. No configurable end-to-end operations/security log retention, redaction evidence or monitor for stuck effects.

<a id="fhm-fr-ops-16"></a>

#### FHM-FR-OPS-16 — Validate realistic production capacity

**Unverified.** k6 harness exists. No authorized realistic concurrent-user, mixed workload, latency or capacity results were provided.


### Student identity

Sources [01_Faheem_SRS_Requirements.pdf](<../docs/Faheem_MVP_All_PDFs_v2/01_Faheem_SRS_Requirements.pdf>) · [07_DSD_Traceability_Matrix.md](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/07_DSD_Traceability_Matrix.md>).
Implementation references [identity.py:103](<../FaheemBE/project/apps/mvp/identity.py#L103>) · [identity.py:233](<../FaheemBE/project/apps/mvp/identity.py#L233>) · [api_urls.py:113](<../FaheemBE/project/apps/mvp/api_urls.py#L113>) · [migrations/0003_create_identity_and_telegram.py:11](<../FaheemBE/project/apps/mvp/migrations/0003_create_identity_and_telegram.py#L11>).

<a id="fhm-fr-idn-01"></a>

#### FHM-FR-IDN-01 — Prove Syrian phone ownership

**Partially implemented.** Fail-closed approved HTTPS verifier contract with one-time proof is tested synthetically. The required approved real zero-cost proof method and delivery evidence remain open.

<a id="fhm-fr-idn-02"></a>

#### FHM-FR-IDN-02 — Use one account per canonical phone

**Fully implemented.** Format and unique constraints prevent duplicate verified phone accounts, including concurrent account insertion.

<a id="fhm-fr-idn-03"></a>

#### FHM-FR-IDN-03 — Allow multiple accounts for one official record

**Fully implemented.** Approved links retain one active record per account and multiple distinct accounts per record. Ownership/private account separation is covered by a passing test.

<a id="fhm-fr-idn-04"></a>

#### FHM-FR-IDN-04 — Interactive academic candidate matching

**Missing.** No ranked or constrained candidate selection. Staff-issued claim invitation only starts after external record identification.

<a id="fhm-fr-idn-05"></a>

#### FHM-FR-IDN-05 — Create provisional academic record

**Partially implemented.** API can create a provenance-labelled self-declared link excluded from official paths and replace it through a verified claim. Dedicated end-user Web/Telegram fallback and full reconciliation remain absent.

<a id="fhm-fr-idn-06"></a>

#### FHM-FR-IDN-06 — Student authentication from both channels

**Partially implemented.** Web login and private-chat one-time linking share one account. Telegram registration, recovery parity and rebinding/revocation journeys are incomplete.

<a id="fhm-fr-idn-07"></a>

#### FHM-FR-IDN-07 — Password change and verified recovery

**Partially implemented.** REST password change and Web/API reset use a short-lived verified chat challenge, with session invalidation. No complete channel parity or live recovery delivery proof.

<a id="fhm-fr-idn-08"></a>

#### FHM-FR-IDN-08 — Protect account/record data separately

**Partially implemented.** Owned queries, private chat, pseudonymous ranking and no grade write access are present. Privacy/disclosure policy, owner matrix tests and admin/session-data lifecycle are incomplete.


### Student results, search and reporting

Sources [01_Faheem_SRS_Requirements.pdf](<../docs/Faheem_MVP_All_PDFs_v2/01_Faheem_SRS_Requirements.pdf>) · [07_DSD_Traceability_Matrix.md](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/07_DSD_Traceability_Matrix.md>).
Implementation references [academic.py:40](<../FaheemBE/project/apps/mvp/academic.py#L40>) · [academic.py:160](<../FaheemBE/project/apps/mvp/academic.py#L160>) · [web_urls.py:156](<../FaheemBE/project/apps/mvp/web_urls.py#L156>) · [telegram.py:131](<../FaheemBE/project/apps/mvp/telegram.py#L131>).

<a id="fhm-fr-rep-01"></a>

#### FHM-FR-REP-01 — Search academic records

**Partially implemented.** Authenticated users can search their own record by normalized prefix or scoped exam number. Privacy-approved broader browse, filtering and deduplication are absent.

<a id="fhm-fr-rep-02"></a>

#### FHM-FR-REP-02 — Show full multi-year student record

**Partially implemented.** Web/API show multi-year marks ordered by calendar/session; bot limits results. Full profile includes gaps in policy, curriculum, provenance and channel parity.

<a id="fhm-fr-rep-03"></a>

#### FHM-FR-REP-03 — Display carried courses and academic status

**Partially implemented.** Projection returns available outcomes and carried course IDs. Full Web/Telegram views and verified official rules are missing.

<a id="fhm-fr-rep-04"></a>

#### FHM-FR-REP-04 — Display consistent checked averages

**Partially implemented.** Core computes scoped annual and cumulative means. Phase/approval and historical policy gaps affect completeness, and Web/Telegram/PDF presentation is incomplete.

<a id="fhm-fr-rep-05"></a>

#### FHM-FR-REP-05 — Offer governed honour boards

**Partially implemented.** API and Telegram query pseudonymous ranked results with a single approved tie mode and caps. Faculty sign-off, year cohorts and Web-facing parity remain outstanding.

<a id="fhm-fr-rep-06"></a>

#### FHM-FR-REP-06 — Arabic mark/transcript reports

**Partially implemented.** Owned scope notices and transcripts render RTL HTML/PDF. Embedding/print/text acceptance, official template completeness, charting and native Telegram delivery remain open.

<a id="fhm-fr-rep-07"></a>

#### FHM-FR-REP-07 — Web and Telegram parity

**Partially implemented.** Channels share canonical results, identity, guides and library functions. Telegram only returns truncated marks, links to Web reports, and lacks several student and search journeys.

<a id="fhm-fr-rep-08"></a>

#### FHM-FR-REP-08 — Show pending and updating results

**Partially implemented.** Web/API show initial pending and update indicators, and Telegram labels some pending marks. Pending rows are attached to annual roster membership, with no enrollment check for the exact scope or complete stale summary rendering.


## Preserved functional requirements (89)

### Legacy registration and authentication

Sources [01_Faheem_SRS_Requirements.pdf](<../docs/Faheem_MVP_All_PDFs_v2/01_Faheem_SRS_Requirements.pdf>) · [07_DSD_Traceability_Matrix.md](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/07_DSD_Traceability_Matrix.md>).
Implementation references [identity.py:53](<../FaheemBE/project/apps/mvp/identity.py#L53>) · [api_urls.py:50](<../FaheemBE/project/apps/mvp/api_urls.py#L50>) · [web_urls.py:107](<../FaheemBE/project/apps/mvp/web_urls.py#L107>).

<a id="fr-auth-01"></a>

#### FR-AUTH-01 — Verified registration and record selection

**Partially implemented.** Web and API create an account atomically after verified proof and issue a session. Linking is a separate supervised step, and an approved live verifier is still required.

<a id="fr-auth-02"></a>

#### FR-AUTH-02 — Syrian mobile format

**Fully implemented.** Validates a canonical 10-digit 09xxxxxxxx string, normalizes Arabic digits, and persists the leading zero.

<a id="fr-auth-03"></a>

#### FR-AUTH-03 — Name validation and matching

**Partially implemented.** Registration validates 2–10 letter or mark words and keeps display name. There is no bounded candidate journey tied to the submitted name.

<a id="fr-auth-04"></a>

#### FR-AUTH-04 — Phone and password login

**Fully implemented.** Web/API provide hashed-password authentication, revocable tokens, route rate limits and a common rejection for unknown phone or wrong password.

<a id="fr-auth-05"></a>

#### FR-AUTH-05 — Revocable session

**Fully implemented.** Hashed token storage, configurable idle and absolute expiry, logout and credential-change invalidation are wired.

<a id="fr-auth-06"></a>

#### FR-AUTH-06 — Verified-chat reset code

**Partially implemented.** An encrypted queued request gives a uniform response and sends a ten-minute random code only to a bound chat. No per-account resend cooldown or reliable delivery status for the user.

<a id="fr-auth-07"></a>

#### FR-AUTH-07 — Consume code and revoke sessions atomically

**Fully implemented.** Reset locks and consumes the challenge, changes the hash, revokes sessions and unused challenges, and audits in one transaction.

<a id="fr-auth-08"></a>

#### FR-AUTH-08 — Authenticated personal profile

**Fully implemented.** The current account’s ID, display name, phone and creation time come from authenticated account ownership. Telegram displays the personal name.


### Legacy identity and account links

Sources [01_Faheem_SRS_Requirements.pdf](<../docs/Faheem_MVP_All_PDFs_v2/01_Faheem_SRS_Requirements.pdf>) · [07_DSD_Traceability_Matrix.md](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/07_DSD_Traceability_Matrix.md>).
Implementation references [identity.py:233](<../FaheemBE/project/apps/mvp/identity.py#L233>) · [migrations/0003_create_identity_and_telegram.py:11](<../FaheemBE/project/apps/mvp/migrations/0003_create_identity_and_telegram.py#L11>) · [academic.py:65](<../FaheemBE/project/apps/mvp/academic.py#L65>).

<a id="fr-idn-01"></a>

#### FR-IDN-01 — Bounded, ranked registration candidates

**Missing.** No candidate list exists. The supervised invitation starts with a record ID already established by staff.

<a id="fr-idn-02"></a>

#### FR-IDN-02 — Claim authorization under multi-account policy

**Fully implemented.** An account-bound one-time invitation and staff approval gate the claim. v2 permits a verified record to have multiple accounts and does not require first-signup exclusivity.

<a id="fr-idn-03"></a>

#### FR-IDN-03 — Exact university-ID claim lookup

**Missing.** University ID is used in roster import, with no student-facing exact-ID lookup or safe preview before claiming.

<a id="fr-idn-04"></a>

#### FR-IDN-04 — One active link per account

**Fully implemented.** The partial unique index preserves one active link per account, and supervised approval atomically replaces it. A test covers two accounts sharing one academic record.

<a id="fr-idn-05"></a>

#### FR-IDN-05 — Provisional record lifecycle

**Partially implemented.** The API creates and links a user-submitted record, excludes it from official eligibility and replaces it on an approved claim. No equivalent standard Web/Telegram journey or standalone review/disposition interface.

<a id="fr-idn-06"></a>

#### FR-IDN-06 — Persist a unique canonical phone

**Fully implemented.** The database enforces a unique exact-format Syrian phone string with its leading zero.

<a id="fr-idn-07"></a>

#### FR-IDN-07 — Separate phone proof and Telegram binding

**Partially implemented.** Verifier boundary is fail-closed and the chat token is one-time. An approved Syrian ownership provider and rebind/revocation workflow are outstanding.

<a id="fr-idn-08"></a>

#### FR-IDN-08 — Atomic verified account and academic linkage

**Partially implemented.** Individual registration and supervised link transactions are atomic. The preserved parent behavior of selecting or creating a record and finalizing it with registration is absent.


### Legacy search

Sources [01_Faheem_SRS_Requirements.pdf](<../docs/Faheem_MVP_All_PDFs_v2/01_Faheem_SRS_Requirements.pdf>) · [07_DSD_Traceability_Matrix.md](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/07_DSD_Traceability_Matrix.md>).
Implementation references [academic.py:65](<../FaheemBE/project/apps/mvp/academic.py#L65>) · [api_urls.py:113](<../FaheemBE/project/apps/mvp/api_urls.py#L113>) · [web_urls.py:211](<../FaheemBE/project/apps/mvp/web_urls.py#L211>).

<a id="fr-srch-01"></a>

#### FR-SRCH-01 — Normalized name search

**Partially implemented.** Uses Arabic normalization and prefix matching on the signed-in user’s record. No authorized multi-record lookup or ranked and paginated search journey.

<a id="fr-srch-02"></a>

#### FR-SRCH-02 — Exam-number search by academic year

**Partially implemented.** Exact canonical number lookup requires year and ownership. Broader approved academic search, UI and result disclosure policy are outstanding.

<a id="fr-srch-03"></a>

#### FR-SRCH-03 — Year and course filters

**Partially implemented.** Own grade reads support course and year. Record search has no course filter and only uses year when given an exam number.

<a id="fr-srch-04"></a>

#### FR-SRCH-04 — Deduplicate official records in search

**Partially implemented.** Own-record search returns at most one canonical record through the unique active link. No wider identity-equivalence and audited merge/split flow exists.

<a id="fr-srch-05"></a>

#### FR-SRCH-05 — Safe search result cards

**Partially implemented.** Own-record search returns official name, ID and provenance. No configurable permitted identity context, course/year card or dedicated Web/Telegram search view.

<a id="fr-srch-06"></a>

#### FR-SRCH-06 — Independent normalized name

**Fully implemented.** Separate normalized and official roster spelling are stored, and matching normalizes Arabic without rewriting official names.


### Legacy academic record

Sources [01_Faheem_SRS_Requirements.pdf](<../docs/Faheem_MVP_All_PDFs_v2/01_Faheem_SRS_Requirements.pdf>) · [07_DSD_Traceability_Matrix.md](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/07_DSD_Traceability_Matrix.md>).
Implementation references [academic.py:24](<../FaheemBE/project/apps/mvp/academic.py#L24>) · [reference.py:150](<../FaheemBE/project/apps/mvp/reference.py#L150>) · [templates/mvp/student.html:38](<../FaheemBE/project/apps/mvp/templates/mvp/student.html#L38>).

<a id="fr-rec-01"></a>

#### FR-REC-01 — Canonical academic profile

**Partially implemented.** Owned record, official attempts and projection share one service. Full profile presentation, source attribution, and applicable rule version are absent from student channels.

<a id="fr-rec-02"></a>

#### FR-REC-02 — Multi-year results

**Fully implemented.** The owned results query reads across calendar years and sessions, and Web groups by year. Per-course canonical identity is preserved across offerings.

<a id="fr-rec-03"></a>

#### FR-REC-03 — Course attempt counts

**Partially implemented.** Projection counts numeric rows per canonical course. This includes ineligible sessions, excludes non-numeric attempts indiscriminately, and lacks full UI presentation.

<a id="fr-rec-04"></a>

#### FR-REC-04 — Unique outstanding courses

**Partially implemented.** Projection deduplicates by course. The student-facing full list and rule/absence eligibility remain incomplete.

<a id="fr-rec-05"></a>

#### FR-REC-05 — Never-attempted curriculum

**Partially implemented.** Computes a list against an imported department curriculum from the available grades. Full verified curriculum, enrollment/completeness reconciliation and student rendering are missing.

<a id="fr-rec-06"></a>

#### FR-REC-06 — Annual and cumulative percentages

**Partially implemented.** Two-decimal simple means and null empty averages exist. Policy must be authorized, policy selection across years is incomplete, and Web displays only the cumulative value.

<a id="fr-rec-07"></a>

#### FR-REC-07 — Applicable academic status

**Partially implemented.** Pending and pass/promoted/fail exist. Full rule states, cited applicable version and per-year outcomes are missing.

<a id="fr-rec-08"></a>

#### FR-REC-08 — Decree-backed grace

**Partially implemented.** Bounded assistance can change outcomes without changing marks. Verified decree, applicability and student-facing explanation are missing.

<a id="fr-rec-09"></a>

#### FR-REC-09 — Annual mark extrema

**Partially implemented.** The API returns maxima and minima for its selected attempt filter. No automatic yearly extrema view or agreed eligible-attempt scope.

<a id="fr-rec-10"></a>

#### FR-REC-10 — Academic progress chart

**Missing.** No chart or comparable progression visualization in API consumers, Web, Telegram or PDF.

<a id="fr-rec-11"></a>

#### FR-REC-11 — Authorized course mark lookup

**Partially implemented.** The API supports course/year filters and Web has scope-specific reports. No dedicated Telegram course lookup, full provenance or equivalent student controls.

<a id="fr-rec-12"></a>

#### FR-REC-12 — Audited carried-course override

**Missing.** No year-scoped carried-course override with signer, prior state, reason, constrained activation and audit.


### Legacy rankings

Sources [01_Faheem_SRS_Requirements.pdf](<../docs/Faheem_MVP_All_PDFs_v2/01_Faheem_SRS_Requirements.pdf>) · [07_DSD_Traceability_Matrix.md](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/07_DSD_Traceability_Matrix.md>).
Implementation references [academic.py:160](<../FaheemBE/project/apps/mvp/academic.py#L160>) · [api_urls.py:139](<../FaheemBE/project/apps/mvp/api_urls.py#L139>) · [telegram.py:158](<../FaheemBE/project/apps/mvp/telegram.py#L158>).

<a id="fr-rank-01"></a>

#### FR-RANK-01 — Annual honour board

**Partially implemented.** A gated anonymous Study Year query returns latest fresh evaluated averages with competition ties. Calendar-year cohort, approval, rank acceptance and Web view are absent.

<a id="fr-rank-02"></a>

#### FR-RANK-02 — Years 4–5 department board

**Partially implemented.** Department/year filters exist. Confirmed faculty eligibility, cohort definition and channel-complete presentation are missing.

<a id="fr-rank-03"></a>

#### FR-RANK-03 — Overall honour board

**Partially implemented.** A guarded top-50 cumulative query works for current evaluated records. Official eligibility and tie/disclosure policies, Web UI and verification remain open.

<a id="fr-rank-04"></a>

#### FR-RANK-04 — Course/session ranking

**Partially implemented.** Exact publication scope and numeric rank exist. Course ranking is restricted by an unrelated completed year-end projection, with governance and UI unfinished.


### Legacy student PDFs

Sources [01_Faheem_SRS_Requirements.pdf](<../docs/Faheem_MVP_All_PDFs_v2/01_Faheem_SRS_Requirements.pdf>) · [07_DSD_Traceability_Matrix.md](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/07_DSD_Traceability_Matrix.md>).
Implementation references [web_urls.py:156](<../FaheemBE/project/apps/mvp/web_urls.py#L156>) · [templates/mvp/report.html:1](<../FaheemBE/project/apps/mvp/templates/mvp/report.html#L1>) · [tests/test_student.py:107](<../FaheemBE/project/apps/mvp/tests/test_student.py#L107>).

<a id="fr-doc-01"></a>

#### FR-DOC-01 — Owned course result notice

**Fully implemented.** A student can open a single owned publication scope and download its generated Arabic RTL result notice.

<a id="fr-doc-02"></a>

#### FR-DOC-02 — Arabic multi-year transcript

**Partially implemented.** On-demand grouped HTML/PDF uses owned marks. Full academic status, complete provenance and acceptance of the report format are outstanding.

<a id="fr-doc-03"></a>

#### FR-DOC-03 — Charts in reports

**Missing.** No report progress/trend chart is rendered.

<a id="fr-doc-04"></a>

#### FR-DOC-04 — Readable Arabic RTL PDF

**Partially implemented.** WeasyPrint path, Arabic fonts and regression fixture exist. The checkout records one Compose Arabic extraction check. Comprehensive print, font, layout, keyboard/screen-reader and supported-document acceptance remains open.


### Legacy lecture library

Sources [01_Faheem_SRS_Requirements.pdf](<../docs/Faheem_MVP_All_PDFs_v2/01_Faheem_SRS_Requirements.pdf>) · [07_DSD_Traceability_Matrix.md](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/07_DSD_Traceability_Matrix.md>).
Implementation references [content.py:25](<../FaheemBE/project/apps/mvp/content.py#L25>) · [drive.py:239](<../FaheemBE/project/apps/mvp/drive.py#L239>) · [web_urls.py:128](<../FaheemBE/project/apps/mvp/web_urls.py#L128>) · [telegram.py:156](<../FaheemBE/project/apps/mvp/telegram.py#L156>).

<a id="fr-lec-01"></a>

#### FR-LEC-01 — Year/course/material tree

**Partially implemented.** Flat, deterministic filtered catalogue and per-course Telegram listing work. The navigable Study Year → course → lecture tree is absent.

<a id="fr-lec-02"></a>

#### FR-LEC-02 — Study-year and archive browsing

**Partially implemented.** Canonical original and calendar year filters exist in Web/API. No complete archive navigator or Telegram year selection.

<a id="fr-lec-03"></a>

#### FR-LEC-03 — Course-specific material browsing

**Partially implemented.** Catalogue scopes to stable course. Full department/semester navigation, Material Type detail and Telegram discovery are absent.

<a id="fr-lec-04"></a>

#### FR-LEC-04 — Bounded library search

**Fully implemented.** Searches normalized title in course/year context, uses stable sorting and deterministic page limits.

<a id="fr-lec-05"></a>

#### FR-LEC-05 — Preview and verified download

**Partially implemented.** Web streams a checksum- and ACL-verified managed PDF. Inline preview UX and full parity and provider-outage acceptance are missing.

<a id="fr-lec-06"></a>

#### FR-LEC-06 — Automated catalogue sync

**Partially implemented.** Scheduler scans and calls official teaching publish. Revision and removal propagation, scan failure detail and provider behavior remain incomplete.

<a id="fr-lec-07"></a>

#### FR-LEC-07 — Canonical course/year metadata

**Fully implemented.** Teaching root scope and published material preserve stable course, calendar year and original Study Year.

<a id="fr-lec-08"></a>

#### FR-LEC-08 — Lecture revision retention

**Partially implemented.** Distinct source revisions can stay available and be tagged by calendar year. No version/current archive policy or staff archive workflow.

<a id="fr-lec-09"></a>

#### FR-LEC-09 — Course archive over multiple years

**Partially implemented.** Stable course and year filters exist. No archive selection UI with version/status lifecycle and verified historical holdings.

<a id="fr-lec-10"></a>

#### FR-LEC-10 — Faculty-to-Platform teaching flow

**Partially implemented.** Read-only Faculty root and managed checksum copy drive publication. Faculty authorization, replay reconciliation and treatment of unavailable sources remain open.

<a id="fr-lec-11"></a>

#### FR-LEC-11 — Handle renamed, moved and deleted sources

**Partially implemented.** Provider IDs, names, parent observations and snapshot digests support reconciliation. A missed file can remain merely unavailable, and duplicate/move behaviors need correction and live verification.

<a id="fr-lec-12"></a>

#### FR-LEC-12 — Approved roots by course

**Fully implemented.** A durable root registry and scope enforce configured ancestry and Drive identity. Provider provisioning is tracked separately.


### Legacy ingestion

Sources [01_Faheem_SRS_Requirements.pdf](<../docs/Faheem_MVP_All_PDFs_v2/01_Faheem_SRS_Requirements.pdf>) · [07_DSD_Traceability_Matrix.md](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/07_DSD_Traceability_Matrix.md>).
Implementation references [drive.py:239](<../FaheemBE/project/apps/mvp/drive.py#L239>) · [ingestion.py:28](<../FaheemBE/project/apps/mvp/ingestion.py#L28>) · [publication.py:108](<../FaheemBE/project/apps/mvp/publication.py#L108>) · [services/ingestion/extractor.py:86](<../services/ingestion/extractor.py#L86>).

<a id="fr-ing-01"></a>

#### FR-ING-01 — Scheduled trusted marks import

**Partially implemented.** Configured Faculty roots feed a scheduler and publish worker. A real official corpus, provider approval and scope staging are outstanding.

<a id="fr-ing-02"></a>

#### FR-ING-02 — Immutable source/revision deduplication

**Fully implemented.** Per-file digest, immutable snapshot reference and separate provider observations deduplicate repeat bytes in the normal path.

<a id="fr-ing-03"></a>

#### FR-ING-03 — Official context validation

**Partially implemented.** Profile verifies exact course/year/session/final headings. Profile scope may be misconfigured independently of its root; additional template/corpus evidence is needed.

<a id="fr-ing-04"></a>

#### FR-ING-04 — Extract official PDF rows

**Partially implemented.** Digital position profiles distinguish final mark, components, zero and absence. No approved official layouts/corpus or robust layout variation support.

<a id="fr-ing-05"></a>

#### FR-ING-05 — Resolve duplicate rows

**Fully implemented.** Same-record conflicts do not replace a reliable mark, matching duplicates deduplicate, and the database enforces one current grade per scope/record.

<a id="fr-ing-06"></a>

#### FR-ING-06 — Apply accepted marks to academic profile

**Partially implemented.** Validated worker feeds Core and refreshes derived state. Some source-choice, row evidence, managed retention and official policy gaps remain.

<a id="fr-ing-07"></a>

#### FR-ING-07 — Authorized manual reprocess

**Partially implemented.** Telegram can pause and resume an existing job. No explicit repeat of terminal parsing after an internal correction or scope-level rescan command.

<a id="fr-ing-08"></a>

#### FR-ING-08 — Detect corrected official document

**Partially implemented.** Metadata priority, per-file revisions and full-list behavior exist. Explicit correction evidence classification and stale metadata tests across actual Drive behavior are incomplete.

<a id="fr-ing-09"></a>

#### FR-ING-09 — Current-only official corrections

**Partially implemented.** Writes changed marks atomically and preserves fallback. Component-only changes, durable fallback evidence and cleanup of superseded value-bearing copies remain incomplete.

<a id="fr-ing-10"></a>

#### FR-ING-10 — Recompute affected results

**Partially implemented.** Publication invalidates impacted records and transactionally enqueues refresh. Full versioned academic calculations, cached-report/index refresh evidence and parity remain incomplete.

<a id="fr-ing-11"></a>

#### FR-ING-11 — Reprocessing idempotency and audit

**Partially implemented.** Version/attempt/digest fences and unique event receipts exist. Rejected rows and complete replay trace are unavailable after artifact disposal.


### Legacy bot administration

Sources [01_Faheem_SRS_Requirements.pdf](<../docs/Faheem_MVP_All_PDFs_v2/01_Faheem_SRS_Requirements.pdf>) · [07_DSD_Traceability_Matrix.md](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/07_DSD_Traceability_Matrix.md>).
Implementation references [telegram.py:51](<../FaheemBE/project/apps/mvp/telegram.py#L51>) · [admin_access.py:12](<../FaheemBE/project/apps/mvp/admin_access.py#L12>) · [operations.py:84](<../FaheemBE/project/apps/mvp/operations.py#L84>) · [management/commands/mvp.py:107](<../FaheemBE/project/apps/mvp/management/commands/mvp.py#L107>).

<a id="fr-adm-02"></a>

#### FR-ADM-02 — Notify qualified admins of registration

**Fully implemented.** Registration writes a sanitized outbox event with a qualified recipient and deduplicated delivery path. Provider-live verification is separate.

<a id="fr-adm-03"></a>

#### FR-ADM-03 — Registration audit access

**Partially implemented.** Security ledger records registration without credentials. No authorized Telegram ledger query, pagination or defined full retention.

<a id="fr-adm-04"></a>

#### FR-ADM-04 — Role-aware command help

**Missing.** Generic fallback describes student results and profile. No Admin/Super Admin help or permissions-aware command catalogue.

<a id="fr-adm-05"></a>

#### FR-ADM-05 — Authorized user listing

**Missing.** No Telegram list-users feature with redaction and pagination.

<a id="fr-adm-06"></a>

#### FR-ADM-06 — Administrative system stats

**Fully implemented.** The operations scope gates counts of accounts and processing jobs, plus a redacted health command.

<a id="fr-adm-07"></a>

#### FR-ADM-07 — Unknown command guidance

**Fully implemented.** Unknown text gets Arabic help and unauthenticated private-command eligibility is enforced.

<a id="fr-adm-08"></a>

#### FR-ADM-08 — Configure and secure Telegram webhook

**Partially implemented.** Installation, configured secret and durable deduplication are implemented. The current operations command has no webhook remove/disable action.

<a id="fr-adm-09"></a>

#### FR-ADM-09 — Production webhook and isolated local polling

**Partially implemented.** HTTPS installation and local legacy polling entry point exist. No dedicated current-MVP durable polling ingestion mode or live webhook proof.

<a id="fr-adm-10"></a>

#### FR-ADM-10 — Webhook configuration status

**Fully implemented.** The operations CLI can install and fetch webhook status and pending count. Wider deployment evidence is tracked under operations.


### Legacy infrastructure

Sources [01_Faheem_SRS_Requirements.pdf](<../docs/Faheem_MVP_All_PDFs_v2/01_Faheem_SRS_Requirements.pdf>) · [07_DSD_Traceability_Matrix.md](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/07_DSD_Traceability_Matrix.md>).
Implementation references [api_urls.py:35](<../FaheemBE/project/apps/mvp/api_urls.py#L35>) · [reference.py:53](<../FaheemBE/project/apps/mvp/reference.py#L53>) · [FaheemBE/project/project/settings.py:38](<../FaheemBE/project/project/settings.py#L38>) · [deploy/compose.yaml:1](<../deploy/compose.yaml#L1>).

<a id="fr-ops-01"></a>

#### FR-OPS-01 — Health and database readiness

**Fully implemented.** Separate /up and /api/v1/health/ready routes exist. Readiness checks PostgreSQL and the recovery hold.

<a id="fr-ops-02"></a>

#### FR-OPS-02 — Deployable environment

**Partially implemented.** Compose, internal networks, Nginx and worker/migration assets exist. Staging HTTPS, deployed health, rollback and operating approval are open.

<a id="fr-ops-03"></a>

#### FR-OPS-03 — Controlled reference seed

**Partially implemented.** Repeatable authoritative reference/roster imports and checksums exist. No complete approved Faculty dataset, end-to-end reconciliation or legacy-data migration evidence.

<a id="fr-ops-04"></a>

#### FR-OPS-04 — Guarded production environment config

**Partially implemented.** PostgreSQL required in production, debug-only legacy paths and secure cookie defaults. Development/default credential handling, proxy trust and full live provisioning need release evidence.

<a id="fr-ops-05"></a>

#### FR-OPS-05 — Server-side abuse controls

**Partially implemented.** DB-backed IP burst limits and ownership checks exist. Approved per-account/phone/session quotas, distributed trusted-proxy qualification and negative coverage are incomplete.

<a id="fr-ops-06"></a>

#### FR-OPS-06 — Telegram-only operational admin

**Fully implemented.** Active production URL routing omits Django Admin and Telegram applies explicit scopes. Individual required administrative functions have separate gaps.

<a id="fr-ops-07"></a>

#### FR-OPS-07 — PostgreSQL production persistence

**Fully implemented.** Driver, migrations, DB role design and isolated PostgreSQL execution exist. SQLite is restricted to development and cannot execute the MVP workflows.


### Legacy student content

Sources [01_Faheem_SRS_Requirements.pdf](<../docs/Faheem_MVP_All_PDFs_v2/01_Faheem_SRS_Requirements.pdf>) · [07_DSD_Traceability_Matrix.md](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/07_DSD_Traceability_Matrix.md>).
Implementation references [content.py:104](<../FaheemBE/project/apps/mvp/content.py#L104>) · [telegram.py:185](<../FaheemBE/project/apps/mvp/telegram.py#L185>) · [management/commands/mvp.py:28](<../FaheemBE/project/apps/mvp/management/commands/mvp.py#L28>).

<a id="fr-com-01"></a>

#### FR-COM-01 — Submit a bounded contribution

**Partially implemented.** Private PDF Telegram intake creates attributable pending record for human review. Requires an approved scanner and test evidence for its true provider flow.

<a id="fr-com-02"></a>

#### FR-COM-02 — Course, type and rights metadata

**Partially implemented.** Intake captures account, course, title and rights evidence. No contribution calendar year, differentiated tip/summary type or complete rights review policy.

<a id="fr-com-03"></a>

#### FR-COM-03 — Attributed student material

**Partially implemented.** Ownership, rights evidence and student-contribution source class are recorded. The public attribution is generic and an approved author-credit policy is missing.

<a id="fr-com-04"></a>

#### FR-COM-04 — Reviewed student study tips

**Missing.** No structured text tip authoring, edit, review and publication path. PDF upload is a different capability.

<a id="fr-com-05"></a>

#### FR-COM-05 — Course software guides

**Partially implemented.** Curated software URLs exist. The command does not capture usable descriptions or structured requirements/version/platform metadata.

<a id="fr-com-06"></a>

#### FR-COM-06 — Curated Zanqa workspace

**Partially implemented.** Course-specific resources, approved links and Web/Telegram entry exist. Full curation structure and release evidence are incomplete.

<a id="fr-com-07"></a>

#### FR-COM-07 — Source-grounded revision plan

**Partially implemented.** Cited extractive quotes and source-only fallback exist. Generated structured plan, exam focus, timing, syllabus scope and model approval remain incomplete.

<a id="fr-com-08"></a>

#### FR-COM-08 — Content reports and takedown

**Partially implemented.** Scoped staff withdrawal immediately hides a material and guide references. No student report queue, complete provider removal or controlled resource-level takedown.


## Quality requirements (26)

### Nonfunctional requirements

Sources [01_Faheem_SRS_Requirements.pdf](<../docs/Faheem_MVP_All_PDFs_v2/01_Faheem_SRS_Requirements.pdf>) · [05_Faheem_Security_Quality_Release.pdf](<../docs/Faheem_MVP_All_PDFs_v2/05_Faheem_Security_Quality_Release.pdf>).
Implementation references [FaheemBE/project/project/settings.py:120](<../FaheemBE/project/project/settings.py#L120>) · [academic.py:40](<../FaheemBE/project/apps/mvp/academic.py#L40>) · [deploy/load.js:1](<../deploy/load.js#L1>) · [deploy/README.md:29](<../deploy/README.md#L29>).

<a id="nfr-01"></a>

#### NFR-01 — Record read latency and peak load

**Unverified.** Harness records p95/p99 and failures. No measured subsecond production-like result or validation of 500–2,000 peak concurrent and 1,000–5,000 active user assumptions.

<a id="nfr-02"></a>

#### NFR-02 — Arabic language and localization

**Partially implemented.** Arabic Web/Telegram, RTL templates, canonical Arabic digits and Damascus timezone exist. ar-SY dates/numbers and complete screen/channel parity are not demonstrated.

<a id="nfr-03"></a>

#### NFR-03 — Authentication, authorization and transport

**Partially implemented.** Password hashes, private Web/bot ownership, durable rate limit and role gates exist. External TLS and scoped rotating service credentials, deeper privacy review and production negative tests remain open.

<a id="nfr-04"></a>

#### NFR-04 — Availability and degradation

**Unverified.** The split architecture preserves grade reads across extraction/guide failures by design. No production-like availability, isolation or recovery measures are available.

<a id="nfr-05"></a>

#### NFR-05 — Structured PostgreSQL and governed storage

**Partially implemented.** PostgreSQL roles, migrations and managed Drive design are present. Approved Laravel Core differs from implemented Django and live managed storage has no verified acceptance.

<a id="nfr-06"></a>

#### NFR-06 — Safe official extraction quality

**Partially implemented.** Exact heading and integer checks, bounded profiles and yearly roster identity are exercised synthetically. Official corpus, record mismatches, exhaustive rejected-row evidence and safety qualification remain open.

<a id="nfr-07"></a>

#### NFR-07 — Pagination and response limits

**Partially implemented.** Catalogue, rank, guide and intake paths have bounds; results may return all attempts, and no broad candidate/search limits are testable before those features exist.

<a id="nfr-08"></a>

#### NFR-08 — Compatibility and migration

**Partially implemented.** Versions in API and workers, PostgreSQL adoption plan, bcrypt upgrade and encrypted payload compatibility exist. Legacy route/consumer compatibility and client migration suite are incomplete.

<a id="nfr-09"></a>

#### NFR-09 — Accessible responsive portal

**Partially implemented.** Arabic semantics, labelled forms and responsive CSS exist. Required keyboard/screen reader and viewport qualification is absent.

<a id="nfr-10"></a>

#### NFR-10 — Stable temporal integrity

**Partially implemented.** FKs anchor offerings/sessions, stable courses and calendar ranges. Policy is chosen by latest attempt year, confirmed enrollment scope and complete time-version reconciliation are missing.

<a id="nfr-11"></a>

#### NFR-11 — Drive synchronization reliability

**Partially implemented.** Recurring persisted scans, source versions and retries exist. No provider quota/backoff evidence, move/deletion recovery acceptance or measured propagation.

<a id="nfr-12"></a>

#### NFR-12 — Safe file handling

**Partially implemented.** Type/size/checksum gates and separate services, plus an explicit student scanner contract, exist. Approved scanner, quarantine lifecycle and actual unsafe-file/full official-PDF checks are incomplete.

<a id="nfr-13"></a>

#### NFR-13 — Audit and safe logs

**Partially implemented.** Actor/target/evidence records, safe warnings and some expiry are implemented. No universal correlation, approved retention, scoped audit access or assurance against identifying data in log/error sinks.

<a id="nfr-14"></a>

#### NFR-14 — Verified Telegram recovery

**Partially implemented.** Post-verification challenge binds a private chat and reset requires that binding. No student-facing unbind/rebind path, provider approval or full delivery/abuse tests.

<a id="nfr-15"></a>

#### NFR-15 — Backups and restore

**Partially implemented.** Encrypted archive script, signed checkpoint and hold exist. Approved RPO/RTO, regular offsite cadence and measured restore with no-resurrection proof are absent.

<a id="nfr-16"></a>

#### NFR-16 — Grounded guides and abstention

**Partially implemented.** Exact quoted text, source IDs/digests and fallback are verified for extractive service. The approved AI model, grounded generated claims and Arabic evaluation remain incomplete.


### MVP quality invariants

Sources [01_Faheem_SRS_Requirements.pdf](<../docs/Faheem_MVP_All_PDFs_v2/01_Faheem_SRS_Requirements.pdf>) · [05_Faheem_Security_Quality_Release.pdf](<../docs/Faheem_MVP_All_PDFs_v2/05_Faheem_Security_Quality_Release.pdf>).
Implementation references [publication.py:108](<../FaheemBE/project/apps/mvp/publication.py#L108>) · [content.py:104](<../FaheemBE/project/apps/mvp/content.py#L104>) · [operations.py:176](<../FaheemBE/project/apps/mvp/operations.py#L176>) · [tests/test_publication.py:206](<../FaheemBE/project/apps/mvp/tests/test_publication.py#L206>).

<a id="nfr-mvp-01"></a>

#### NFR-MVP-01 — Atomic publication, linking and durable operations

**Partially implemented.** Grade and internal effects are atomic on PostgreSQL and approved links have their own transaction. Signup-plus-record, full provider effects and before/after commit recovery qualification are incomplete.

<a id="nfr-mvp-02"></a>

#### NFR-MVP-02 — Account isolation on a shared academic record

**Fully implemented.** One active link per account permits shared official rows while profile remains strictly account-owned. The multi-account privacy test passed.

<a id="nfr-mvp-03"></a>

#### NFR-MVP-03 — Current-only data throughout lifecycle

**Partially implemented.** Canonical grade row is updated in place and affected guide/material access can be withdrawn. Active-backed older raw snapshots, provider-side deletion, offsite retention and stale restore need closure.

<a id="nfr-mvp-04"></a>

#### NFR-MVP-04 — Isolate long-running work and prioritize critical tasks

**Partially implemented.** Separate marks/guide workers and constrained inference/extraction exist. Content copy work shares the scan pass and no aging, production resource/load isolation or cross-worker service guarantees were demonstrated.

<a id="nfr-mvp-05"></a>

#### NFR-MVP-05 — Separate Faculty and student publishing authority

**Fully implemented.** Trusted roots and parser worker own Faculty intake, while bound private Telegram upload creates a reviewed/scanned teaching contribution. The active path cannot write official grades through student content.

<a id="nfr-mvp-06"></a>

#### NFR-MVP-06 — Serve existing functions during isolated failure

**Partially implemented.** Grade reads depend on committed DB state and independent UI; guides have source-only fallback. Full fault matrix and provider/worker/service availability evidence are outstanding.

<a id="nfr-mvp-07"></a>

#### NFR-MVP-07 — Prevent resurrection on restore

**Partially implemented.** Hold and HMAC checkpoint guard recovery, but restoring and reconciling corrections/takedowns, ACLs and queued effects are procedural with no independent complete drill.

<a id="nfr-mvp-08"></a>

#### NFR-MVP-08 — Arabic RTL Web and PDF output

**Partially implemented.** RTL templates, fonts and content tests exist, with a recorded Compose Arabic extraction sample. Full fixture, text copy, print, script and accessibility qualification remains open.

<a id="nfr-mvp-09"></a>

#### NFR-MVP-09 — Complete requirements-to-test evidence

**Partially implemented.** The 40-feature crosswalk indexes 255 IDs, CI and 23 tests exist. Objective positive/negative cases per ID and signed full-release evidence are missing.

<a id="nfr-mvp-10"></a>

#### NFR-MVP-10 — Minimize personal and sensitive data

**Partially implemented.** Role controls, private Telegram chats, own-account API projection and constrained inference inputs exist. Formal disclosure approval, retained evidence/PII lifecycle and negative matrix are incomplete.


## Marks decisions

### Team decisions

Sources [Faheem_Consolidated_Decisions_and_Gap_Analysis_v0.1.md](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/01_Decisions_and_Traceability/Faheem_Consolidated_Decisions_and_Gap_Analysis_v0.1.md>).
Implementation references [publication.py:30](<../FaheemBE/project/apps/mvp/publication.py#L30>) · [ingestion.py:106](<../FaheemBE/project/apps/mvp/ingestion.py#L106>) · [academic.py:132](<../FaheemBE/project/apps/mvp/academic.py#L132>) · [operations.py:120](<../FaheemBE/project/apps/mvp/operations.py#L120>).

- **Q01–Q23 — Official digital PDF facts and source selection. Partially implemented.** The register provides collective facts, not every individual Q01–Q14 prompt. Parser checks a configured official final column and bounds 0–100, with absence distinct from zero. Exact approved templates, metadata ordering proof and profile/scope binding remain open.
- **Q24–Q33 — Student communications and annual identity. Partially implemented.** Year-bound confirmed roster plus normalized name resolves known rows; student reads show scope pending/updating. Actual affected-student assignment, enrollment and full stale/notices policy are incomplete.
- **Q34 — Workshop item explicitly inapplicable. Superseded or inapplicable.** The source register marks Q34 inapplicable.
- **Q35–Q42 — Replacement source and row fallback. Partially implemented.** Mixed correction preserves prior marks for omissions, blanks, unreadable and ambiguous rows and logs no-change. Durable failed-row reasons and component-only correction semantics remain open.
- **Q43–Q57 — Qualified Telegram notifications. Partially implemented.** Zero reliable correction emits a sanitized recipient-scoped event with aggregation, terminal FAILED/UNKNOWN and recorded manual resend. Status lookup, broad delivery audit and exact retention proof are absent.
- **Q58–Q68 — Document context and individually reliable rows. Partially implemented.** All-page context gate and row-level Core acceptance are implemented, with atomic commit and initial pending. Context-to-slot verification, durable row evidence and evidence-led new student handling are absent.
- **Q69–Q82 — Logical grade, source and identity model. Partially implemented.** Annual identity, content revision/metadata separation, grade/provenance fences and current-only values exist. Evidence retention, nullable states and source changes need policy-complete treatment.
- **Q83–Q96 — Polling and ingestion lifecycle. Partially implemented.** Persistent polling, immutable snapshots, preferred-source and current-version checks, retries and restricted partial counts exist. Missing safe terminal re-extract, durable checkpoint reuse, explicit priority/aging and full reconciliation.
- **Q97–Q112 — Core and Ingestion ownership. Partially implemented.** Core-owned jobs, annual matching, fallback and publication are wired; service has no grade write network. Core Django operates the Drive poll itself and the separate discovery/progress contracts are absent.
- **Q113–Q128 — Job/attempt/manifest contract. Partially implemented.** Versioned extraction request/response, encrypted checksum artifact and attempt fences exist. Missing correlation, independent artifact reference protocol, durable excluded evidence and progress events.
- **Q129–Q144 — Atomic source fencing and recovery. Partially implemented.** Locked PostgreSQL publication, latest committed fallback, durable effects, idempotency and pending derived view exist. Stale values are discarded, older-source regression and structured audited internal repair are open.
- **Q145–Q162 — Physical grade and provenance controls. Partially implemented.** BIGINT, slot constraints, null/zero and unique scoped grades, private artifacts and transactional outbox exist. Minimal permanent evidence and component/row-disposition modeling remain open.

### Delegated decisions

Sources [Faheem_DSD_MARK_Delegated_Decisions_Q163-Q220.md](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/01_Decisions_and_Traceability/Faheem_DSD_MARK_Delegated_Decisions_Q163-Q220.md>).
Implementation references [publication.py:108](<../FaheemBE/project/apps/mvp/publication.py#L108>) · [ingestion.py:23](<../FaheemBE/project/apps/mvp/ingestion.py#L23>) · [operations.py:84](<../FaheemBE/project/apps/mvp/operations.py#L84>) · [academic.py:132](<../FaheemBE/project/apps/mvp/academic.py#L132>).

- **Q163 — Internal BIGINT record ID. Fully implemented.** The Academic Record migration uses a bigint identity.
- **Q164 — Separate unresolved identity candidates. Missing.** Unresolved rows are dropped rather than stored as candidates with evidence/state. Staff claim invitations solve account linkage, a different workflow.
- **Q165 — One verified annual number and link. Fully implemented.** Annual FKs and unique constraints cover year/exam and year/record. Roster input mandates evidence and verification time.
- **Q166 — Independent Current Grade. Fully implemented.** Current grade references the canonical scope and record, independent of revision/history metadata.
- **Q167 — Content revision distinct from metadata. Fully implemented.** Per-file content hash and appendable provider observations preserve that distinction.
- **Q168 — Row reference tied to extraction source. Fully implemented.** Manifest records page/row and versioned source/attempt IDs; current grade records exact source revision and row.
- **Q169 — Interpretable persistent provenance. Partially implemented.** Digest, row ref and protected snapshot remain. No independent durable row disposition and fallback reason retained after manifest cleanup.
- **Q170 — Version and checksum on artifact read. Fully implemented.** Core checks manifest correlation and source digest, persists encrypted bytes, then decrypts and verifies stored payload before use.
- **Q171 — Lock stable publication scope. Fully implemented.** Core locks the stable PostgreSQL scope row. The concurrent first publish test passed.
- **Q172 — Unique scope state, version and fingerprint. Fully implemented.** Schema enforces distinct scope and valid initial versus published states.
- **Q173 — FKs and external references. Partially implemented.** FKs enforce most internal links, managed checksum/ACL and approved roots protect external references. Profile context and some direct references still need cross-check.
- **Q174 — Commit gates for source and state. Partially implemented.** Expected version, current attempt and local winner are checked; remote metadata check targets selected file only and lacks committed-source priority flooring in some cases.
- **Q175 — Identify publication event. Fully implemented.** UUID event, event type, scope and publication version form a durable idempotency key/payload.
- **Q176 — Per-consumer idempotency. Fully implemented.** Composite receipt uniqueness and transactions protect the internal effect.
- **Q177 — Guard derived input fingerprint. Fully implemented.** Publication and policy invalidate an input revision; refresh locks it and hashes policy, curriculum, evidence and marks.
- **Q178 — Protect evidence during artifact cleanup. Partially implemented.** Cleanup guards active snapshots but expires raw manifests even when current evidence digests refer to their contents. No extracted durable minimum.
- **Q179 — Audited re-extraction for internal error. Missing.** Pause/Resume applies to open jobs. Terminal successful or no-change attempts have no authorized parser-upgrade replay with auditable repair reason.
- **Q180 — Official evidence only, no direct mark edit. Fully implemented.** Active Web/API cannot write grades directly. Private extraction has no DB and bot staff do not enter numeric values.
- **Q181 — Pre-create scope. Fully implemented.** Reference import creates slot and scope before extraction jobs can reference it.
- **Q182 — BIGINT and opaque correlation. Partially implemented.** Internal rows use BIGINT and jobs use UUID. Full service correlation ID and attempt envelope are missing.
- **Q183 — Official final independent of components. Fully implemented.** Position profile isolates official final and optional components. No component sum creates a final.
- **Q184 — Single nullable bounded grade. Fully implemented.** Database constrains 0–100 and requires a reason exactly when final is absent.
- **Q185 — Preserve unchanged provenance. Partially implemented.** Mixed and identical corrections preserve unchanged finals and their provenance. Component-only changes and persistent per-row disposition are not represented.
- **Q186 — Order metadata separately from content. Fully implemented.** Observed metadata/version and discovery count can change independently of content.
- **Q187 — Protected source references and permanent minimum evidence. Partially implemented.** DB FKs and cleanup protect active snapshots; permanent self-contained row proof is absent.
- **Q188 — Audited merge and split of academic identities. Missing.** No workflow for evidence-led merge/split and atomic repair of verified links and downstream projections.
- **Q189 — Configurable five-minute polling and regular full reconciliation. Fully implemented.** Default five-minute scanning resumes and restarts full sweeps, giving reconciliation more often when healthy. Provider propagation remains unmeasured.
- **Q190 — Private durable snapshot and backup. Partially implemented.** Volume, private file handling and digest exist, with an artifact backup script. Actual encrypted offsite restore on approved cadence is missing.
- **Q191 — Best-effort source freshness. Partially implemented.** Rechecks selected remote file plus latest local rank, and polls. No refresh of competing remote files before commit or proof for source transition edge cases.
- **Q192 — Deletion before versus after commit. Fully implemented.** Selected explicitly trashed source cannot publish. Existing published grade references are preserved.
- **Q193 — Transient mark retry and alert. Fully implemented.** Backoff/jitter caps at 15 minutes and threshold five emits a delayed alert while retaining retryability. Error taxonomy is handled separately.
- **Q194 — Checksum- and profile-bound stage resume. Missing.** Expired attempts restart extraction. No validated stage checkpoint reuse.
- **Q195 — Official-first work priority with aging. Missing.** Marks and guides have separate queues, but teaching and marks discovery share a scanner and no priority-aging policy exists.
- **Q196 — 30-day safe snapshot cleanup. Partially implemented.** Removes older unreferenced snapshots, based on snapshot creation, while retaining active dependencies. Completion-based age, permanent compact evidence and race/orphan handling are incomplete.
- **Q197 — Asynchronous command and progress/result contract. Partially implemented.** Async internal queue and operator status exist. Extractor call inside worker is synchronous and lacks formal start/progress/result endpoints.
- **Q198 — Versioned correlation envelope. Partially implemented.** Manifest carries job, attempt, revision, digest and profile. Source, snapshot and correlation IDs are not an end-to-end envelope.
- **Q199 — At-least-once delivery with idempotent effects. Fully implemented.** Durable eligible work is reconstructed; outbox receipt and effect transaction handle replay. Telegram terminal sends use a separate policy.
- **Q200 — PostgreSQL and Redis. Fully implemented.** Compose implements both, without Kafka.
- **Q201 — Private verified artifact access. Partially implemented.** Private encrypted bytes, digest check and cleanup deadline exist. No scoped expiring retrieval contract and no durable compact evidence.
- **Q202 — Service authentication and isolation. Partially implemented.** Private networking, separate token principals and no extractor DB channel exist. Internal traffic is plain HTTP with static tokens, without short-lived identity.
- **Q203 — Operational error classes. Partially implemented.** Context/row/supersession states and separate Telegram unknown exist. Core catches broadly and lacks consistent stage, code, retryability and unknown commit taxonomy.
- **Q204 — Policy-based logs and notification retention. Partially implemented.** Terminal notifications and processed Telegram updates expire at 30 days. Retention is hardcoded and no general operations/audit retention exists.
- **Q205 — Academic summary freshness and graduation guard. Partially implemented.** Revision/hash and projection pending label exist, but no retained stale summary payload/date presentation or graduation computation.
- **Q206 — Idempotent refresh against latest inputs. Fully implemented.** Row lock, guard by input/computed revision and latest-input calculation prevent stale computation overwriting current state.
- **Q207 — Zero-reliable alert versus partial query. Partially implemented.** Zero-reliable correction creates alert and /operation shows counts. No per-reason partial evidence query and production recipient proof.
- **Q208 — Default 10-minute batching and recipient trace. Fully implemented.** Configurable event availability window, per-event recipient attempts, and grouped messages exist.
- **Q209 — Terminal send and authorized manual retry. Fully implemented.** FAILED/UNKNOWN are terminal, explicit confirmation is required for UNKNOWN, and retry actor/reason persist. Mock delivery test passed.
- **Q210 — Recover internal dispatch without retrying terminal send. Fully implemented.** Locked outbox and recipient attempt tracking separate delivery types. Interrupted send transitions to unknown rather than resending.
- **Q211 — Official document correction and internal repair. Partially implemented.** Official updates come from the trusted Drive workflow. No documented, supported audited re-extraction of a terminal source after an internal defect.
- **Q212 — New marks plus clearly stale derived values. Partially implemented.** Current marks are immediately queryable. Invalidation clears the old summary; interface shows pending and the API can retain its timestamp, but the previous dated summary is absent.
- **Q213 — Non-destructive cutover and rollback. Partially implemented.** Adoption SQL, backup plan and reversible MVP migration are present and fresh forward/reverse passed. Actual production cutover/live reconciliation and rollback are open.
- **Q214 — Fixed acceptance fixtures. Partially implemented.** 23 tests cover selected mixed/collision/replay contexts. No complete official corpus, property tests, provider outage or planned crash suite.
- **Q215 — Prevent unreliable publication and identity linkage. Partially implemented.** Profile/annual identity and account scope gates exist. Scope/profile consistency, unknown rows, correction ordering and pilot still need evidence.
- **Q216 — Measure subsecond reads under realistic load. Unverified.** k6 exists, actual p95/p99 and validated concurrency do not.
- **Q217 — End-to-end operational metrics and alerts. Partially implemented.** Aggregate status and retry warning/alert exist. No request-to-event correlation, metrics backend or exact per-stage lag alerting.
- **Q218 — Drive, worker and PostgreSQL fault injection. Partially implemented.** Concurrency, retry/replay and mocked selected source are covered. No full pre/post-commit process kill, broker loss, Drive outage or DB restore suite.
- **Q219 — Authorized operation and evidence-bound student claim. Fully implemented.** Scoped bot roles and job pipeline own administrative actions; student endpoints have no grade writes and linking requires invitation/staff evidence.
- **Q220 — Official pilot and rollout decision. Unverified.** Synthetic checks do not supply an authorized Faculty PDF comparison, operational evidence or sign-off; Pilot worksheet says NOT EXECUTED.

## Business rules and governance

### Business and architecture rules

Sources [02_Faheem_Business_Rules.pdf](<../docs/Faheem_MVP_All_PDFs_v2/02_Faheem_Business_Rules.pdf>) · [03_Faheem_Architecture_and_TDR.pdf](<../docs/Faheem_MVP_All_PDFs_v2/03_Faheem_Architecture_and_TDR.pdf>) · [07_Faheem_Decisions_and_Open_Issues.pdf](<../docs/Faheem_MVP_All_PDFs_v2/07_Faheem_Decisions_and_Open_Issues.pdf>).
Implementation references [publication.py:108](<../FaheemBE/project/apps/mvp/publication.py#L108>) · [academic.py:89](<../FaheemBE/project/apps/mvp/academic.py#L89>) · [content.py:75](<../FaheemBE/project/apps/mvp/content.py#L75>) · [FaheemBE/project/project/urls.py:8](<../FaheemBE/project/project/urls.py#L8>) · [deploy/compose.yaml:1](<../deploy/compose.yaml#L1>).

- **ADR-001 — Students Web and Telegram, Admin Telegram. Partially implemented.** Both student channels and Telegram-only production Admin exist. Feature parity is incomplete. GAP-13 records a Telegram-only student preference as unresolved, so Web remains in scope.
- **ADR-002 / TDR-01 — Approved Laravel Core and hybrid deployment. Missing.** Hybrid boundaries are implemented with Django and private services. README records Django as the implementation choice, while approvals in docs/ still say Laravel. An authoritative replacement ADR was not found.
- **ADR-003 — Domain ownership. Partially implemented.** Academic, content, identity, Drive, operations and inference owners are represented. Django runs polling and the broad worker DB grant limits strict ownership proof.
- **TDR-02 — PostgreSQL canonical store. Fully implemented.** Actual PostgreSQL migrations, locking, role design and successful PostgreSQL verification.
- **TDR-03 — Physical ERD conditional. Decision or approval open.** Candidate SQL and executable Django SQL differ in field names and shape. Composite slots and grades exist, while final approved ERD and workloads remain open.
- **TDR-04 — Hybrid REST, Webhook, in-process Core. Partially implemented.** In-process modules, versioned private REST and fail-closed webhook exist. OpenAPI and ordered progress/evidence contracts, internal TLS and live Telegram verification remain open.
- **TDR-05 — Queue direction and amendment. Partially implemented.** PostgreSQL durable state and Redis implement Q200. Older Laravel/PostgreSQL-queue language remains in the broader docs, with no amended approval or global aging policy.
- **TDR-06 — Ubuntu VPS/Compose/Nginx deployment. Partially implemented.** Deployable stack exists. Provider staging, proxy TLS, alerts, restore and realistic load require approved evidence.
- **RB-01 — Phone ownership, private accounts and shared official record. Partially implemented.** Unique phone, scoped multi-account links and supervised claims exist. Approved verifier and complete claim/relink/recovery journeys remain open.
- **RB-02 — Retention by data class. Partially implemented.** Official DB grades are current-only and Faculty teaching revisions can remain. Archive lifecycle, student replacement/deletion and provider/backup cleanup are incomplete.
- **BR-ERD-01 — Independent exam sessions. Fully implemented.** Same course/year in two official sessions has independent scope and marks.
- **BR-ERD-02 — Calculations use proven official policies. Partially implemented.** Evidence-bound staging and versioned scope exist. Signed actual rules and year-by-year replay are open.
- **BR-ERD-03 — One Course across repeat offerings. Fully implemented.** Stable code and ID are reused and original Study Year is protected.
- **BR-ERD-04 / 04A / 05 — Required global Study Year. Fully implemented.** Required 1–5 FK independent of Academic Year. Official data remediation is a separate gate.
- **BR-AVG-01–05 — Latest eligible value, unique passed course means, original year and empty result. Partially implemented.** The engine performs those calculations, but applies the latest year’s policy to historical attempts. Authority and channel rendering are incomplete.
- **BR-STAT-01–02 / BR-AID-01–05 / BR-CONF-01 — Year-end assistance without changing the mark. Partially implemented.** Limited exact-match rules and pass/promotion/fail exist. Graduation, supplementary cases, rule precedence and full approved thresholds are absent. Illustrations at 58/59 and four carried courses require official support.
- **BR-SC-01 — Reject global context ambiguity, tolerate independent unsafe rows. Partially implemented.** Position context, row exclusion and fallback exist. The earlier blanket rejection is superseded. Scope binding and permanent failed-row evidence are incomplete.
- **BR-RS-07 — Supreme admin emergency authorization. Partially implemented.** Two separately enrolled active approvers are required for an existing request. Enrolment, initiation and approval proof remain unfinished.
- **BR-PUB-01 — Automatically publish trusted marks and Faculty teaching. Partially implemented.** Both branches run after copy verification. Live acceptance, scope/profile provisioning and correction-order safeguards are outstanding.
- **BR-BC-01 — Resolve official corrections in order. Partially implemented.** Metadata priority exists. Invalid newer context can make a previously superseded older source eligible.
- **BR-BC-02 — Preserve last good state across provider failures. Partially implemented.** A failed download or extract leaves existing marks in place initially. Later re-ranking can accept older input under some states.
- **BR-BC-03 — Withdraw superseded copies and prevent restore resurrection. Partially implemented.** Database unlisting and deferred provider trash exist. Permanent removal and independent restore reconciliation remain open.
- **BR-BC-04 — Encrypted offsite backups for at most 30 days. Partially implemented.** Encrypted dump/archive script exists. Scheduling, offsite transfer, expiry enforcement and verified restores are missing.
- **BR-BC-05 — Controlled logs and durable recovery evidence. Partially implemented.** Some TTLs and signed checkpoints exist. Full audit retention and reconciliation remain incomplete.
- **BR-ST-01–02 — Faculty read-only and managed Platform archive. Partially implemented.** Distinct identities and governed copies exist. Folder hierarchy, ongoing ACL checks, archive and deletion proof are incomplete.
- **BR-GATE-01–04 — Evidence for authoritative academic decisions. Partially implemented.** Refs, activation date range, actor and unavailable state exist. Approved authority materials, full precedence, worked cases and UI are incomplete.
- **Legacy BR groups — Historical marks, identity, ranking, PDF and operations policies. Superseded or inapplicable.** BR-01–08, 10–16, 20–21, 30–33, 40–45, 50–52 and 60–62 map to the active requirements above. Highest mark, unscoped exam number, email reset, fixed calendar, three-minute watcher and stored historical mark values yield to later rules.

### Open release and product decisions

Sources [07_Faheem_Decisions_and_Open_Issues.pdf](<../docs/Faheem_MVP_All_PDFs_v2/07_Faheem_Decisions_and_Open_Issues.pdf>) · [05_Faheem_Security_Quality_Release.pdf](<../docs/Faheem_MVP_All_PDFs_v2/05_Faheem_Security_Quality_Release.pdf>).
Implementation references [deploy/acceptance/README.md:1](<../deploy/acceptance/README.md#L1>) · [reference.py:53](<../FaheemBE/project/apps/mvp/reference.py#L53>) · [admin_access.py:42](<../FaheemBE/project/apps/mvp/admin_access.py#L42>) · [academic.py:236](<../FaheemBE/project/apps/mvp/academic.py#L236>).

- **EX-RS-01 / OD-RS-43–44 — Emergency admin recovery. Partially implemented.** Independent approval quorum can rotate an existing recovery request. Enrollment, starting recovery, replacement/loss of approvers and drills remain open.
- **EX-RS-02 — Approved Syrian phone ownership at zero platform verification cost. Decision or approval open.** Fail-closed verifier contract exists. Approved provider, ownership mechanism, funding terms and live evidence are outstanding.
- **EX-RS-03 — Trustworthy correction order. Partially implemented.** Metadata policy and local checks exist. Older-source regression and real ordering/rename/deletion qualification remain open.
- **EX-RS-04 — Approved RPO/RTO and successful restore. Decision or approval open.** No signed target, approved retention destination or measured recovery time is available.
- **EX-RS-05 — No resurrection of withdrawn files or replaced grades. Partially implemented.** Hold and independent checksum gate exist. Newer evidence replay, provider ACL reconciliation and independent restore remain unverified.
- **DEC-01 — Student record disclosure. Decision or approval open.** Only own-record search and gated pseudonymous rank are implemented. Broader disclosure requires approval.
- **DEC-02 — Legal scope of grace rules. Decision or approval open.** Actual validated decree and rule precedence absent.
- **DEC-03 — Claim proof. Partially implemented.** Staff evidence and one-time record/account invitation enforced. Accepted proof methods, matching allowance and collision review remain open.
- **DEC-04 — No-email recovery. Partially implemented.** Private bound chat code is present. Real delivery, relink/lost-chat handling and acceptance are open.
- **DEC-05 — API compatibility strategy. Partially implemented.** Active v1 namespace changed, legacy routes are isolated, and no full adapter or tested client transition exists.
- **DEC-06 — Drive authorization. Partially implemented.** Configured provider roles and approved roots exist. Real Faculty/managed credentials, approved roots and ACL evidence are absent.
- **DEC-07 — Academic period configuration. Partially implemented.** Canonical calendar, offerings and slot validation exist. Approved calendar and period input reconciliation remain open.
- **DEC-08 — Seed provenance and rollback. Partially implemented.** Evidence/hash and transactional import exist. No approved complete reference and legacy seed or rehearsed intended data rollback.
- **DEC-09 — Quality targets. Unverified.** A load harness and status exist. No production-like results or approved recovery targets.
- **DEC-10 — Roles and scope. Partially implemented.** Two roles and action scopes exist. Full operator matrix, enrollment and approval walkthrough remain open.
- **DEC-11 — Phone and Telegram binding. Decision or approval open.** Account binding is independent of the separately approved phone ownership method, which remains open.
- **DEC-12 — Historical immutable/exclusive linking. Superseded or inapplicable.** Governed relinking and multi-account ownership supersede the old restriction. Merge/split remains missing.
- **DEC-13 — Student-created records. Partially implemented.** Provisional linkage and verified replacement exist. Independent review and merge/reconciliation are incomplete.
- **DEC-14 — Signed effective promotion override. Missing.** No separate effective-year override with signer, prior state and applicability.
- **DEC-15 — Canonical subject identity. Partially implemented.** Stable offerings and aliases exist. Approved equivalence and versioned curricula remain open.
- **DEC-16 — Dual-Drive lifecycle. Partially implemented.** Provider roles, copy and cleanup code exist. Archive policy and provider lifecycle evidence are open.
- **DEC-17 — Objection corrections. Partially implemented.** Current-Only fallback is wired. Ranking regression, excluded row evidence and restore integrity remain open.
- **DEC-18 — Usability and accessibility. Unverified.** Responsive Arabic UI exists. Keyboard, viewport and assistive-technology acceptance is unavailable.
- **DEC-19 — Contribution rights and safety. Decision or approval open.** Human review and scanner contract exist. Approved rights policy/provider and report/takedown acceptance remain open.
- **DEC-20 — AI provider and evaluation. Decision or approval open.** Extractive fallback exists. Generative provider, privacy terms and Arabic quality/safety qualification are absent.

### Baseline gap register

Sources [Faheem_Consolidated_Decisions_and_Gap_Analysis_v0.1.md](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/01_Decisions_and_Traceability/Faheem_Consolidated_Decisions_and_Gap_Analysis_v0.1.md>) · [README.md](<../deploy/acceptance/README.md>).
Implementation references [publication.py:30](<../FaheemBE/project/apps/mvp/publication.py#L30>) · [ingestion.py:147](<../FaheemBE/project/apps/mvp/ingestion.py#L147>) · [deploy/acceptance/README.md:1](<../deploy/acceptance/README.md#L1>).

- **GAP-01 — Context versus row rejection. Partially implemented.** Both gates exist. Independent scope binding and permanent rejected-row evidence are incomplete.
- **GAP-02 — Correction order. Partially implemented.** Metadata order exists. Full remote competitor refresh and protection from older-source regression are incomplete.
- **GAP-03 — Periodic marks polling and reconciliation. Fully implemented.** Persisted scoped polls and unseen-file checks implement the active mechanism. Provider acceptance remains an external gate.
- **GAP-04 — Queue and TDR amendment. Partially implemented.** PostgreSQL, Redis and outbox are implemented. Cross-domain amendment/approval remains outstanding.
- **GAP-05 — Async derived state. Partially implemented.** Outbox refresh and pending indication exist. A dated stale summary and official per-period rules are incomplete.
- **GAP-06 — Source facts for identity. Partially implemented.** Yearly number plus name matched to verified roster. New identity review and approved corpus are missing.
- **GAP-07 — Digital PDF profile. Partially implemented.** Position and required headings replace OCR/course-code assumptions. Layout and exact scope qualification are open.
- **GAP-08 — Current-only and provenance. Partially implemented.** Canonical current values and refs exist. Durable minimum evidence, old copies and restore are incomplete.
- **GAP-09 — Stable lock row. Fully implemented.** Pre-created scopes and successful PostgreSQL concurrent publication test.
- **GAP-10 — Best-effort provider freshness. Partially implemented.** Selected file and local observed priority are checked. Other eligible providers may have changed unseen.
- **GAP-11 — Core-owned job and manifest. Partially implemented.** Private actual extraction and artifact checksum exist. Formal async start/progress/result schema and per-row trace remain incomplete.
- **GAP-12 — Correct outdated acceptance criteria. Partially implemented.** Synthetic suite covers context stop plus row fallback. Older published docs remain inconsistent and official cases have no run evidence.
- **GAP-13 — Student delivery scope. Decision or approval open.** Approved Web and Telegram remain in scope. The Telegram-only preference lacks ratification.
- **GAP-14 — Admin delivery. Partially implemented.** Recipient qualification, aggregation and manual terminal retry exist. Delivery status UX and live evidence are missing.
- **GAP-15 — Restore without regression. Partially implemented.** Hold and checkpoint exist. Independent restore plus newer evidence replay are unverified.
- **GAP-16 — Versioned academic rules. Partially implemented.** Cited dated policies and controlled activation exist. Signed institution rules and worked cases remain missing.
- **GAP-17 — Phone proof and recovery. Partially implemented.** Verifier and private chat code exist. Approved phone proof and full recovery/rebind remain open.
- **GAP-18 — Executable traceability. Partially implemented.** 255-ID feature crosswalk, CI and 23 tests exist. Complete requirement/positive/negative test evidence is missing.
- **GAP-19 — Retention of evidence. Partially implemented.** Active snapshot protection and artifact TTL exist. Permanent interpretable row evidence is missing.
- **GAP-20 — No-change processing. Partially implemented.** Terminal job outcome and unchanged numeric provenance exist. Component-only changes and separate processing event are absent.
- **GAP-21 — Named archive verification. Decision or approval open.** The named Faheem_v2.zip is absent. The available unpacked v2 source, export variants and manifests were used.
- **GAP-22 — Performance, availability and restore. Unverified.** Harnesses and runbooks exist without qualified measurements or signed release evidence.

### ERD open decisions

Sources [04_Faheem_Data_Model_ERD.pdf](<../docs/Faheem_MVP_All_PDFs_v2/04_Faheem_Data_Model_ERD.pdf>) · [07_Faheem_Decisions_and_Open_Issues.pdf](<../docs/Faheem_MVP_All_PDFs_v2/07_Faheem_Decisions_and_Open_Issues.pdf>).
Implementation references [migrations/0001_create_academic_catalogue.py:12](<../FaheemBE/project/apps/mvp/migrations/0001_create_academic_catalogue.py#L12>) · [migrations/0002_create_official_marks_workflow.py:11](<../FaheemBE/project/apps/mvp/migrations/0002_create_official_marks_workflow.py#L11>) · [deploy/permissions.sql:3](<../deploy/permissions.sql#L3>).

- **ERD-OD01 — Assessment slots and session lifecycle. Partially implemented.** Composite assessment slot and planned offerings exist, but official session eligibility, completion and authority are unresolved.
- **ERD-OD02 — Physical key and index approval. Decision or approval open.** BIGINT core keys and UUID operation IDs are implemented. Workload-index and final physical design approval are absent.
- **ERD-OD03 — FK and DDL proof. Partially implemented.** Exam year, offering, scope, grade version and revision constraints run on PostgreSQL. Profile semantic binding and full constraint coverage remain incomplete.
- **ERD-OD04 — Current publication revision and concurrency. Fully implemented.** Stable scope/version and attempt lock verified in the concurrent PG test.
- **ERD-OD05 — Link atomicity and phone verification. Partially implemented.** One active link and transactional approval implemented. Provider approval and signup+record finalization remain open.
- **ERD-OD06 — Current-only across stores. Partially implemented.** One active grade; obsolete raw source copies, backup lifecycle and interpretability controls remain unfinished.
- **ERD-OD07 — Workload and indexing evaluation. Unverified.** Indexes exist; no representative explain/load results for read, search and boards.
- **ERD-OD08 — Safe restore and no resurrection. Partially implemented.** Database hold/checkpoint exist; full independent replay and restore evidence missing.
- **ERD-OD09 — Physical component boundaries. Partially implemented.** Separate roles and private service network protect grade writer, but worker role has broad schema rights and runtime service identity is static.
- **ERD-OD10 — Dual Drive physical setup. Unverified.** Distinct client scopes exist. Verified live ownership and ACL proof are absent.
- **ERD-OD11 — Marks year folders and remaining hierarchy. Partially implemented.** Approved root stores year; managed copies use common folder plus UUID-like file names.
- **ERD-OD12 — Managed and Faculty access mechanism. Partially implemented.** Checks owner configuration, ancestry, size and permission allowlist, but live ACL/readability and delegation validation are missing.
- **ERD-OD13 — Provider metadata/version experiment. Partially implemented.** Distinguishes observations and content revisions. Live provider edge cases and source-order rollback protection need proof.
- **ERD-OD14 — Deletion and restore evidence. Unverified.** Provider trash and safe hold exist. Archived restore and no-resurrection proof are absent.
- **ERD-OD15 — Telegram intake contract. Partially implemented.** Private bounded PDF and scoped moderation exist. Approved scan/rights, contract and operator workflow coverage are incomplete.
- **ERD-OD16 — Valid official PDF archive. Partially implemented.** Stable snapshot retention and managed copies exist. Approved archival organization and expiry evidence missing.
- **ERD-OD17 — Superseded PDF cleanup. Partially implemented.** Revokes database links and conditionally trashes copies. Permanent deletion and backup expiry proof are absent.

### ERD consolidated gaps

Sources [04_Faheem_Data_Model_ERD.pdf](<../docs/Faheem_MVP_All_PDFs_v2/04_Faheem_Data_Model_ERD.pdf>) · [07_Faheem_Decisions_and_Open_Issues.pdf](<../docs/Faheem_MVP_All_PDFs_v2/07_Faheem_Decisions_and_Open_Issues.pdf>).
Implementation references [migrations/0004_create_academic_policies.py:11](<../FaheemBE/project/apps/mvp/migrations/0004_create_academic_policies.py#L11>) · [academic.py:89](<../FaheemBE/project/apps/mvp/academic.py#L89>) · [publication.py:108](<../FaheemBE/project/apps/mvp/publication.py#L108>).

- **ERD-CG-01 — Assessment slot and mark state. Partially implemented.** DB has slot, reason and bounded null/zero, but official absent/unattempted and complete reason semantics are pending.
- **ERD-CG-02 — Latest session if absent or unattempted. Partially implemented.** A policy toggle includes missing attempts and configured eligible orders. Faculty rule and per-year application are unsettled.
- **ERD-CG-03 — Rule priorities and conflicts. Partially implemented.** Staged rules validate bounds and no overlapping dates. No rule precedence for decrees/exception types or validated policy suite.
- **ERD-CG-04 — Year-end completeness. Partially implemented.** Authorized evidence and numeric/curriculum checks exist. Complete official offerings, enrollments and all expected results are not reconciled.
- **ERD-CG-05 — Retroactive policy application. Partially implemented.** Activation time window and non-overlap are enforced. No authorized supersession or historical recomputation strategy.
- **ERD-CG-06 — A source spanning multiple scopes. Partially implemented.** Model presumes a single configured scope and extractor verifies same context every page. Multi-scope/split policy remains open; no unsupported partial partition should publish.
- **ERD-CG-07 — Publication verification evidence. Partially implemented.** Checksummed encrypted manifest and row refs are present. Required durable proof for ambiguous/fallback rows is absent.
- **ERD-CG-08 — Unify processing and operation attempts. Partially implemented.** Marks use a single Core job/attempt sequence; guide/content/provider operations still have different state envelopes.
- **ERD-CG-09 — No resurrection after restore. Unverified.** Hold and checkpoint code, no executed approved test for later correction or takedown.
- **ERD-CG-10 — Projection storage and lag. Partially implemented.** Revision and hash persist, with no measured freshness lag or complete stale-value UX.
- **ERD-CG-11 — Official identity/course-code scope. Partially implemented.** Verified roster anchors an annual number and stable record. PDF does not need persistent ID or course code; verified name/profile variants and identity review are open.
- **ERD-CG-12 — Future course equivalence and versioned curriculum. Missing.** No governed versioned curriculum or equivalence/replacement model.
- **ERD-CG-13 — Annual evaluation and calculation scope relation. Partially implemented.** Year-end inputs are per year but projection is one row per record; no stored per-year evaluation reference.
- **ERD-CG-14 — Policy retention independent of mark history. Partially implemented.** Dated versions exist and marks are current-only. No approval for retention or independent evidence about which rule each output used.

### Ingestion and design open issues

Sources [07_Faheem_Decisions_and_Open_Issues.pdf](<../docs/Faheem_MVP_All_PDFs_v2/07_Faheem_Decisions_and_Open_Issues.pdf>) · [06_DSD_Contracts_Tests_Sprints.md](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/06_DSD_Contracts_Tests_Sprints.md>).
Implementation references [drive.py:239](<../FaheemBE/project/apps/mvp/drive.py#L239>) · [ingestion.py:147](<../FaheemBE/project/apps/mvp/ingestion.py#L147>) · [deploy/acceptance/README.md:1](<../deploy/acceptance/README.md#L1>).

- **ING-OPEN-01 / DSD-SYNC-01 — Select and prove real discovery mechanism. Partially implemented.** Marks poll under the newer decision; Changes/Watch are historical candidates. Live provider and teaching synchronization proof remains open.
- **ING-OPEN-02 / DSD-Q01–02 / DSD-ING-01 — Official corpus, layout/completeness and reliable fields. Decision or approval open.** Synthetic fixed-profile layouts only; approved real fixture pack and exact in-scope proof needed. Numeric course code and stable student ID are not assumed inside the PDF.
- **ING-OPEN-03 / DSD-Q04 — Correction priority and official academic authority. Partially implemented.** Metadata order runs, with stale older fallback still possible. Faculty academic assistance/decree remains unsigned.
- **ING-OPEN-04 / DSD-STOR-01 — Copy/publish ownership and controls. Partially implemented.** Core's Drive adapter copies; extraction does not write official results. Full managed-copy repair and lifecycle workflow missing.
- **ING-OPEN-05 — Scanned or unsupported official layouts. Decision or approval open.** Current baseline assumes digital text. If image-only official input is introduced, there is no approved OCR or safe third profile path.
- **ING-OPEN-06 — Cursor expiry/long outage. Partially implemented.** Page-token restart and recurring new polls exist. No end-to-end verification of lost scans or recovery after prolonged provider outage.
- **ING-OPEN-07 — Multi-document/multi-scope processing. Decision or approval open.** One official scope is the normal baseline. Exceptional multi-scope behavior and linking remain unapproved.
- **ING-OPEN-08 / DSD-Q03 — Actual Shared Drive and student/Admin rights. Decision or approval open.** Provider client/scopes are coded. Operational account types, roots, ACL and rights are unverified.
- **ING-OPEN-09 / OD-RB02 — Retain only safe metadata and necessary evidence. Partially implemented.** Current-only state, expiring artifacts and source refs exist. Approved deletion evidence, full retention and readable permanent row proof are missing.
- **DSD-Q05 — Approved phone proof. Decision or approval open.** See EX-RS-02.
- **DSD-Q06 / DSD-REC-01 — Proven restore objectives and safety. Decision or approval open.** See EX-RS-04/05. Hold and checkpoint mechanics exist.
- **DSD-IDN-01 — Evidence-based identity resolver. Partially implemented.** Roster plus annual number and name works. Unknown/colliding records need evidence and controlled disposition.
- **DSD-ACA-01 — Constrained year-end rule engine. Partially implemented.** Policy window and outcome engine are coded with missing official rules and annual scope.
- **DSD-PUB-01 — Atomic commit, outbox and compare against current revision. Partially implemented.** PostgreSQL locks and concurrency tests pass. Older-source fallback and actual fault injection remain.
- **DSD-OPS-01 — At-least-once and reconcile. Partially implemented.** Internal effect receipts work, with no full unknown provider-effect reconciliation or shared checkpoint service.
- **DSD-SEC-01 — Scoped service and Telegram controls. Partially implemented.** Admin and runtime separation work, with static internal bearer credentials and insufficient deployment proof.
- **DSD-AI-01 — Grounded guide and fallback. Partially implemented.** Quote-only path and fallback exist. Generated model, Arabic quality and contractual trust tests are missing.
- **OD-ARCH / OD-COMP / OD-INT — Architecture, components and integration. Partially implemented.** Django/private runtimes deployed in code; framework approval, internal service protection and compatible API/event envelope are open.
- **OD-SC / OD-DA / OD-RS / IP §4.7 — Source, approved Admin matrix, security/reliability and integration policy. Partially implemented.** The active workflow demonstrates role gating and durable effects. Open items above still require full acceptance.

## Acceptance and release evidence

### Marks acceptance cases

Sources [10_Test_Strategy_and_Acceptance.md](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/07_Testing_and_Fixtures/10_Test_Strategy_and_Acceptance.md>).
Implementation references [tests/test_publication.py:85](<../FaheemBE/project/apps/mvp/tests/test_publication.py#L85>) · [tests/test_publication.py:206](<../FaheemBE/project/apps/mvp/tests/test_publication.py#L206>) · [services/ingestion/test_extractor.py:42](<../services/ingestion/test_extractor.py#L42>).

- **AC-01 — Publish a trustworthy correction row. Partially implemented.** Real synthetic PDF verifies the official column/zero; mocked worker publishes through Core. Official Faculty first/correction pair remains unrun.
- **AC-02 — Blank final falls back. Partially implemented.** Passing PostgreSQL fixture preserves prior value and provenance. Durable per-row fallback decision still absent.
- **AC-03 — Unreadable value falls back without inventing zero. Partially implemented.** Validated worker uses null and publisher keeps prior numeric values on unresolved rows. Complete official-fixture and per-row fallback proof are outstanding.
- **AC-04 — Unresolved identity does not affect known rows. Partially implemented.** Passing test excludes a reused annual number with mismatched name and publishes another row. Durable exclusion evidence and official collision corpus are absent.
- **AC-05 — Conflicting duplicate excluded. Partially implemented.** Passing mixed fixture preserves prior mark when two same-record finals differ. It does not retain the conflict evidence or a structured disposition.
- **AC-06 — Document context rejection. Partially implemented.** Both parser and Core reject differing fixed context in synthetic tests. Approved profiles/corpus and independent context-to-slot check are absent.
- **AC-07 — Re-evaluate metadata-only changes. Partially implemented.** Synthetic observation version change reorders source and supersedes pending job. Real provider and concurrent refresh scenarios remain open.
- **AC-08 — Do not pick older document when newer unavailable. Partially implemented.** Unavailable higher local observation blocks older source in a passing test. Expired/invalid/withdrawn and unseen remote cases need separate coverage.
- **AC-09 — Confirmed provider deletion before commit blocks. Partially implemented.** Core scope state test passes; worker maps explicit provider trash. No authorized real Drive deletion or end-to-end recovery run.
- **AC-10 — After-commit crash replays only effects. Partially implemented.** Receipt replay and no second event passed. No actual worker/database interruption at the durability boundary.
- **AC-11 — No-change preserves version and provenance. Partially implemented.** Reordered equivalent finals and mixed corrections passed. A component-only correction is incorrectly treated as no change if components must refresh; typed processing event absent.
- **AC-12 — Initial zero-reliable remains pending. Fully implemented.** Passing test shows pending scope with zero publication events.
- **AC-13 — Existing publication plus zero reliable rows produces one restricted event. Fully implemented.** Passing synthetic test produces one event, preserves grade and avoids a new publication event.
- **AC-14 — Failed or unknown Telegram send never auto-retries. Partially implemented.** UNKNOWN -> authorized manual resend passed using mock. Terminal FAILED is handled in code. Explicit FAILED test, live provider and authorized-recipient evidence are outstanding.
- **AC-15 — Committed marks coexist with stale derivation. Partially implemented.** Projection invalidation and idempotent refresh passed, while UI lacks the previous dated stale value and native bot summary.
- **AC-16 — Two publishers serialize on first scope. Fully implemented.** PostgreSQL concurrency test passed with one commit/event. Wider fault injection is a separate gate.

### Official pilot worksheet

Sources [14_Pilot_Validation_and_Release_Gate.md](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/09_Pilot_and_Acceptance/14_Pilot_Validation_and_Release_Gate.md>) · [README.md](<../deploy/acceptance/README.md>).
Implementation references [deploy/acceptance/README.md:33](<../deploy/acceptance/README.md#L33>) · [tests/test_publication.py:85](<../FaheemBE/project/apps/mvp/tests/test_publication.py#L85>).

- **S1 — Approve one initial official document. Unverified.** Synthetic worker and PDF tests exist; authorized real PDF with reconciled roster and row comparison missing.
- **S2 — Run official correction with blank/unreadable marks. Unverified.** Mixed synthetic cases passed; no pilot source pair or signed fallback results.
- **S3 — Exercise official identity conflict. Unverified.** Synthetic annual-number and conflicting row scenarios passed; approved identity evidence and signed exclusion missing.
- **S4 — Change real Drive metadata without content change. Unverified.** Synthetic priority test passed; actual Drive provider behavior not measured.
- **S5 — Delete source before publication. Unverified.** Synthetic deletion state test passed; provider-backed trial missing.
- **S6 — Replay publication job/event. Unverified.** Synthetic duplicate/receipt coverage passed; no operational pilot run.
- **S7 — Crash around commit. Unverified.** No live pilot process kill before/after commit, DB/worker outage measurement or restore results.
- **S8 — Student sees stale-derived state. Unverified.** Pending synthetic projection exists. Official pilot has no Web/Telegram freshness record.
- **S9 — Real scoped zero-reliable alert and no retry. Unverified.** Mock UNKNOWN + resend passed; live Telegram result/approval absent.

### Full MVP E2E catalogue

Sources [05_Faheem_Security_Quality_Release.pdf](<../docs/Faheem_MVP_All_PDFs_v2/05_Faheem_Security_Quality_Release.pdf>).
Implementation references [deploy/acceptance/README.md:1](<../deploy/acceptance/README.md#L1>) · [tests/test_publication.py:85](<../FaheemBE/project/apps/mvp/tests/test_publication.py#L85>) · [tests/test_student.py:25](<../FaheemBE/project/apps/mvp/tests/test_student.py#L25>) · [tests/test_content.py:15](<../FaheemBE/project/apps/mvp/tests/test_content.py#L15>).

- **E2E-DRV-01 — Historical and changed Drive scans. Partially implemented.** Recursive paged scan persists its position. No complete provider-backed bootstrap/replay and rename/move suite.
- **E2E-DRV-02 — Source unavailable or withdrawn. Partially implemented.** Committed grades persist initially and polling returns. Full provider alert/recovery and no source regression are outstanding.
- **E2E-DRV-03 — Authorized managed copy with intact bytes. Partially implemented.** Code verifies ACL/parent/size/digest before publish and content download. Managed live ACL and link-outage proof are missing.
- **E2E-ING-01 — Faculty PDF through all stages. Partially implemented.** Core worker test mocks Drive and extraction, standalone parser uses synthetic PDF. Full real Faculty path remains unrun.
- **E2E-ING-02 — Reject document context wholly. Partially implemented.** Synthetic context rejection passes. The older whole-document rule is amended to permit trustworthy independent rows.
- **E2E-ING-03 — Duplicate rename/change events. Partially implemented.** Source version, digest and publication idempotency exist. Provider rename/replay acceptance pending.
- **E2E-ING-04 — Similar names without unsafe merge. Partially implemented.** Exact verified year/exam plus normalized name prevents the tested cross-year mismatch. Candidate review and official collisions remain unverified.
- **E2E-COR-01 — Current-only DB/PDF/logs/Platform. Partially implemented.** Current DB row and independent versions work. Snapshot evidence/minimization, provider deletion and backup proof remain incomplete.
- **E2E-COR-02 — Separate exam sessions. Partially implemented.** Schema and normal writer isolate sessions. Dedicated real end-to-end session correction evidence missing.
- **E2E-COR-03 — Late older correction never wins. Partially implemented.** Local version checks exist. Synthetic probe showed an older available observation can win after the latest observation is context-rejected.
- **E2E-ACA-01 — Assistance and unique carried courses. Partially implemented.** Synthetic engine covers uniqueness and preserved mark. Official thresholds and exact faculty year-end outcomes unresolved.
- **E2E-ACA-02 — Latest eligible lower mark. Partially implemented.** Local academic test covers the selection logic. Per-period policy data and production presentation outstanding.
- **E2E-ACA-03 — Retake counted in original year. Partially implemented.** Local synthetic catalogue/engine tests passed. Approved reference and student result acceptance outstanding.
- **E2E-CONT-01 — Human moderation before contribution publish. Partially implemented.** Code gates submitted -> approved -> scanned -> copied. No complete live intake/moderate/reject/publish/withdraw evidence.
- **E2E-CONT-02 — Faculty updates and archived revisions. Partially implemented.** Revisions and filtering exist. Archive/current semantics, live copy tests and deletion reconciliation missing.
- **E2E-AI-01 — Untrusted input or unavailable AI produces safe source-only result. Partially implemented.** Extractive worker abstains and Core has fallback. No full failure/adversarial evaluation for approved generation.
- **E2E-ID-01 — Two linked accounts preserve privacy. Fully implemented.** Passing synthetic test verifies distinct profile data and shared official record.
- **E2E-ID-02 — No approved proof means no activation. Fully implemented.** Passing registration test denies unapproved verifier and enforces one-time proof.
- **E2E-OPS-01 — Recover after committed worker failure. Partially implemented.** Replay and receipt behavior demonstrated. Process/broker crash and effect proof missing.
- **E2E-OPS-02 — Priority and retry isolation. Partially implemented.** Marks and guide workers are separate. No aging/general priority or mixed-load proof.
- **E2E-DR-01 — No restore resurrection. Partially implemented.** Synthetic hold test passed. Approved restored archive with later withdrawal/correction proof absent.
- **E2E-PERF-01 — Peak concurrency and subsecond reads. Unverified.** k6 harness only; no measurements.
- **E2E-SEC-01 — Roles and independent admin recovery. Partially implemented.** Implementation checks active scoped roles and quorum. Full impersonation, recovery initiation and provider acceptance not run.
- **E2E-PDF-01 — Arabic RTL, copy and search. Partially implemented.** HTML test runs and repository records one Compose PDF extraction. Full layout, readability, browser and PDF fixture matrix remains unverified.

### Quality and business cases

Sources [02_Faheem_Business_Rules.pdf](<../docs/Faheem_MVP_All_PDFs_v2/02_Faheem_Business_Rules.pdf>) · [05_Faheem_Security_Quality_Release.pdf](<../docs/Faheem_MVP_All_PDFs_v2/05_Faheem_Security_Quality_Release.pdf>).
Implementation references [tests/test_academic.py:12](<../FaheemBE/project/apps/mvp/tests/test_academic.py#L12>) · [tests/test_student.py:25](<../FaheemBE/project/apps/mvp/tests/test_student.py#L25>) · [tests/test_publication.py:85](<../FaheemBE/project/apps/mvp/tests/test_publication.py#L85>) · [deploy/acceptance/README.md:1](<../deploy/acceptance/README.md#L1>).

- **AC-ACA-01 — Count one failed Course across multiple attempts. Partially implemented.** Synthetic test verifies canonical course deduplication for a passed course. The precise repeated-failure acceptance fixture was not run.
- **AC-ACA-02 — Latest eligible 55 beats prior 80 in the rule. Fully implemented.** A synthetic equivalent picked latest 72 over prior 91. The specific documented 55/80 pair was not a test input.
- **AC-ACA-03 — Preserve assisted numeric 58. Fully implemented.** Synthetic policy expects original numeric value in eligible averages.
- **AC-ACA-04 — Combine current and older outstanding courses. Partially implemented.** Engine deduplicates across all stored attempts. Exact signed five-course worked case remains missing.
- **AC-ACA-05 — Attribute later pass to original Study Year. Fully implemented.** Repeat catalogue and synthetic original-year average passed.
- **AC-ACA-06 — Correction replaces current mark and refreshes. Partially implemented.** Local DB correction and projection passed. Non-current artifact/backup cleanup and official results remain open.
- **AC-ACA-07 — Reject unsafe context for a document. Partially implemented.** Current approved behavior preserves independently trustworthy rows. Synthetic invalid heading/context rejected.
- **AC-ACA-08 — Results remain available while guide worker fails. Partially implemented.** Separated code path and source-only fallback exist. Integrated failure drill is absent.
- **AC-ACA-09 — Unreviewed student contribution stays private. Partially implemented.** State checks enforce. Actual Telegram/scanner/Drive acceptance not run.
- **AC-ACA-10 — Reject registration without real approved proof. Fully implemented.** Mocked approved-verifier negative test passes and Telegram binding is independent.
- **AC-ACA-11 — Do not apply a 2026 policy outside its dates. Partially implemented.** Staging and activation time bounds exist. Historical attempt policy bug and signed examples remain missing.
- **AC-ACA-12 — Restore after withdrawal keeps file unavailable. Unverified.** Hold and signed checkpoint exist. Full restore and content gate test absent.
- **Q-SEC-01–04 — Phone gate, shared privacy, role controls and approver independence. Partially implemented.** Student negative tests pass. Full Super Admin role/recovery exercises and provider evidence missing.
- **Q-ACA-01–05 — Latest eligible, unique carried, assistance, original year, decree window. Partially implemented.** Synthetic engine tests cover core formulas; definitive eligibility, applicability and authority missing.
- **Q-ING-01–03 — Unsafe context, governed correction and unavailable source. Partially implemented.** Context/fallback tests pass with synthetic inputs. Provider lifecycle and no older rollback remain incomplete.
- **Q-PUB-01–02 — Trusted Faculty auto-publication and student human approval. Partially implemented.** Pipeline and reviewed state in code. Official/live provider and role workflow proof open.
- **Q-OPS-01–03 — Worker crash, dispatcher crash and AI timeout isolation. Partially implemented.** Duplicate and pending mechanisms tested, actual failures and recovery drills missing.
- **Q-RST-01–02 — No deleted file or prior mark after restore. Unverified.** Hold/checkpoint exist, complete restore evidence absent.
- **Q-PERF-01 — Peak-user latency and queue metrics. Unverified.** Unmeasured.
- **Q-RTL-01 — Readable searchable Arabic output. Partially implemented.** HTML fixture passes and earlier isolated rendered-text evidence exists. Full visual/PDF acceptance missing.
- **Q-E2E-01 — Exhaustive release traceability. Partially implemented.** 255-ID crosswalk and small executable suite exist. Full acceptance from requirements to evidence is incomplete.

### DSD tests and release gates

Sources [06_DSD_Contracts_Tests_Sprints.md](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/06_DSD_Contracts_Tests_Sprints.md>) · [06_Faheem_Sprint_Backlog.pdf](<../docs/Faheem_MVP_All_PDFs_v2/06_Faheem_Sprint_Backlog.pdf>).
Implementation references [deploy/acceptance/README.md:1](<../deploy/acceptance/README.md#L1>) · [tests/test_publication.py:85](<../FaheemBE/project/apps/mvp/tests/test_publication.py#L85>) · [tests/test_academic.py:12](<../FaheemBE/project/apps/mvp/tests/test_academic.py#L12>).

- **DSD-TST-SYNC-01–04 — Bootstrap, concurrent changes, restart and outage. Partially implemented.** Persisted recursive scan and retry are implemented. Provider/restart tests matter under the newer polling strategy instead of requiring a Changes token.
- **DSD-TST-DRV-01–03 — Verified copy, withdrawal preservation and superseded cleanup. Partially implemented.** Copy/grade gates and revoke/trash exist. Full ACL/real-provider and deletion proofs missing.
- **DSD-TST-ING-01–03 — Multipage, identity ambiguity and absent row. Partially implemented.** Synthetic tests cover context and isolated row safety. No official layout/coverage and durable disposition; old reject-all expectations yield to Q35–Q68.
- **DSD-TST-IDN-01 — Evidence-based new official record from unresolved ingestion. Missing.** Verified roster import creates records. Unknown extracted identities do not form a reviewed creation queue.
- **DSD-TST-IDN-02 — Replace & Relink. Partially implemented.** API provisional replacement and verified claim are atomic. Full audit and multi-record merge/split workflow missing.
- **DSD-TST-ACA-01–03 — Latest lower, assistance numeric invariant, original year. Partially implemented.** Synthetic equivalents passed. Approved academic evidence and authoritative period scope remain needed.
- **DSD-TST-PUB-01–02 — Context rejection and competing corrections. Partially implemented.** Synthetic context and concurrency tests passed. Older-source regression and substantive provider scenarios require closure.
- **DSD-TST-OPS-01–03 — Post-commit crash, unknown effect and restore. Partially implemented.** Replay/hold primitives tested, full process/provider and restore drills absent.
- **DSD-TST-AI-01 — Degraded guide returns sources. Partially implemented.** Code has fallback and extractive abstention test. Integrated timeout scenario remains.
- **DSD-TST-CNT-01 — Reviewed contribution before visibility. Partially implemented.** Role, status, scanner and copy gates exist. Full operator/live-provider exercise missing.
- **DSD-TST-SEC-01–02 — Admin rejected for role mutation, phone proof gate. Partially implemented.** Phone gate test passed. Scoped role check exists without full negative integration suite.
- **BLOCK-01 / BLK-ID-01 — Approve phone verification. Decision or approval open.** EX-RS-02 open.
- **BLOCK-02–05 / BLK-ACA-01 / BLK-AID-01 — Official PDF facts, completeness, Drive rights and academic authority. Decision or approval open.** Approved corpus, eligible absence/calendar policy, exact Drive setup and decree are outstanding.
- **BLOCK-06 / BLK-DATA-01 — Final physical design. Decision or approval open.** PostgreSQL constraints run, but physical ERD approval and production cutover remain open.
- **RELEASE-01 / BLK-DR-01 — Proven RPO/RTO, restore and deletion. Unverified.** No approved objectives/restore evidence.
- **RELEASE-02 / BLK-PERF-01 — Real service and peak concurrent workload. Unverified.** No p95/p99 or workload proof.
- **RELEASE-03 / BLK-REC-01 / BLK-SEC-01 — Production boundaries, recovery, roles and security. Partially implemented.** Deployment assets and role controls exist. Live TLS/service identity, role/recovery tests and log policy remain open.
- **RELEASE-04 / BLK-PUB-01 / BLK-CONT-01 — Full release and official publication/content/AI gates. Partially implemented.** Partial implementation and synthetic coverage are insufficient for the official pilot and full MVP.

## Delivery and historical traceability

### Marks implementation backlog

Sources [09_Implementation_Roadmap_and_Backlog.md](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/06_Implementation_Plan/09_Implementation_Roadmap_and_Backlog.md>).
Implementation references [deploy/acceptance/README.md:1](<../deploy/acceptance/README.md#L1>) · [tests/test_publication.py:85](<../FaheemBE/project/apps/mvp/tests/test_publication.py#L85>) · [tests/test_publication.py:206](<../FaheemBE/project/apps/mvp/tests/test_publication.py#L206>).

- **IMPL-01 — Stable PostgreSQL scope lock. Fully implemented.** Concurrent first publish test passed.
- **IMPL-02 — Current Grade uniqueness and NULL reason. Fully implemented.** FK, mark range and reason constraints with zero tests.
- **IMPL-03 — Drive metadata and revision order. Partially implemented.** Observations and reprioritization exist. Committed source regression and provider evidence are open.
- **IMPL-04 — Immutable snapshot and checked manifest. Fully implemented.** Snapshot digest and encrypted/revalidated manifest tested.
- **IMPL-05 — Digital table extraction. Partially implemented.** Known profile and strict context work in synthetic PDFs. Approved corpus and profile-to-scope proof missing.
- **IMPL-06 — Resolve annual identity. Partially implemented.** Verified roster and name work. Unresolved candidates and authoritative layout/roster corpus are absent.
- **IMPL-07 — Independent row validation. Partially implemented.** Safe rows, conflicts and null reasons implemented. Independent permanent row disposition is incomplete.
- **IMPL-08 — Fallback from latest committed grades under lock. Fully implemented.** Mixed correction test preserves blank/conflicting/absent previous marks.
- **IMPL-09 — Atomic grade, provenance, version, outbox. Fully implemented.** One PostgreSQL transaction and one concurrent winner.
- **IMPL-10 — Idempotent internal outbox consumer. Fully implemented.** Receipt is written with side effect; replay test passed.
- **IMPL-11 — Derived refresh and visible staleness. Partially implemented.** Recomputation is fenced. Previous dated summary is hidden and complete period policy is missing.
- **IMPL-12 — Scoped Telegram alerts and terminal send. Partially implemented.** Recipient ledger and explicit resend work synthetically. Provider and operator status evidence remain open.
- **IMPL-13 — Recovery/deletion. Partially implemented.** Selected-source check and leases exist. Stage replay and failure drills are missing.
- **IMPL-14 — Full acceptance fixtures. Partially implemented.** Repository has useful tests; signed official corpus and full fault, ownership and provider qualification are missing.
- **P0–P1 — Reconciliation, data and contracts. Partially implemented.** Governance precedence, candidate vs runtime mappings, final ERD and approved contracts still need closure.
- **P2–P3 — Extraction through publication. Partially implemented.** Working synthetic vertical slice, official template/identity scope proof and rollback prevention remain open.
- **P4–P5 — Student/Admin and recovery. Partially implemented.** Channels, controls and recovery primitives exist, with missing parity, audit, operator and actual failure qualification.
- **P6 — Official pilot. Unverified.** No executed approved pilot or official sign-off.

### MVP sprint and design slices

Sources [06_Faheem_Sprint_Backlog.pdf](<../docs/Faheem_MVP_All_PDFs_v2/06_Faheem_Sprint_Backlog.pdf>) · [06_DSD_Contracts_Tests_Sprints.md](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/06_DSD_Contracts_Tests_Sprints.md>).
Implementation references [deploy/acceptance/features.json:1](<../deploy/acceptance/features.json#L1>) · [deploy/acceptance/README.md:12](<../deploy/acceptance/README.md#L12>).

- **S0 / SL-01 — Foundation and environment. Partially implemented.** Django/PostgreSQL, CI and Compose exist. Approved Core framework/TDR and intended deploy evidence remain open.
- **S1 / SL-02 — Verified accounts and identity. Partially implemented.** Fail-closed verifier and claim/recovery mechanics exist. Approved provider and matching/claim/recovery UX remain open.
- **S2 / SL-03–06 — Catalog, sync, storage and marks. Partially implemented.** Core scoring and publication operate synthetically. Live Drive/official PDFs, old-source fencing and governed evidence remain open.
- **S3 / SL-07 — Academic evaluator and official rules. Partially implemented.** Stable catalogue and engine exist. Authority, period-specific rule handling and advanced results remain open.
- **S4 / SL-08 — Search, records, rankings and reports. Partially implemented.** Arabic Web/API and bot slices exist. Full search UI, charts, ranking governance and accessibility remain open.
- **S5 / SL-09 — Faculty library and archive. Partially implemented.** Verified managed PDF path and filterable library are present. Tree, full lifecycle, archive and live provider evidence remain incomplete.
- **S6 / SL-09–10 — Contributions and guides. Partially implemented.** Bot moderation and extractive fallback exist. Reporting/review UX, scanner and rights, approved model and evaluation are unfinished.
- **S7 / SL-11 — Admin, operational controls and recovery. Partially implemented.** Scoped bot commands, durable queue/effects and hold/backup exist. Missing operator functions, failure recovery and monitored deployment proof.
- **S8 / SL-12 — Integrated MVP qualification. Partially implemented.** Local tests and crosswalk exist. Release gates remain open.

### Historical defects carried forward

Sources [06_Faheem_Sprint_Backlog.pdf](<../docs/Faheem_MVP_All_PDFs_v2/06_Faheem_Sprint_Backlog.pdf>) · [ITE_Refined_Product_Backlog_v0_1.xlsx](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/04_Historical_References_Superseded/ITE_Refined_Product_Backlog_v0_1.xlsx>).
Implementation references [FaheemBE/project/project/urls.py:8](<../FaheemBE/project/project/urls.py#L8>) · [deploy/acceptance/README.md:1](<../deploy/acceptance/README.md#L1>) · [management/commands/mvp.py:47](<../FaheemBE/project/apps/mvp/management/commands/mvp.py#L47>).

- **D-01 — Default shared Admin password. Fully implemented.** Active production Admin role assignment uses verified Telegram ID, bootstrap, and scoped grant. Legacy code is debug-only.
- **D-02 — Unauthenticated operator endpoints. Fully implemented.** Active privileged Telegram commands require server-evaluated scopes. Legacy routes are disabled by default and barred outside debug.
- **D-03 — Reset validation. Fully implemented.** New password passes the same validation as registration and changes atomically with challenge/session updates.
- **D-04 — No-email recovery. Partially implemented.** Verified chat recovery is wired. Delivery evidence and lost-chat/manual re-verification are absent.
- **D-05 — Telegram stats. Fully implemented.** Scoped /stats queries real account and job tables.
- **D-06 — Year 4–5 unattempted course gaps. Partially implemented.** Curriculum data and absent-attempt calculation exist. Complete verified department curricula and rendering are open.
- **D-07 — Unsafe student record claim. Fully implemented.** Only an account-bound authoritative invitation and scoped approval can link an official record.
- **D-08 — Stale leaderboard cache. Partially implemented.** Fresh revision filtering removes stale rows and rank is computed live. Official cohort/tie and continuous visibility/rebuild acceptance remain open.
- **D-09 — Duplicate watchers. Partially implemented.** Redis locks and persisted scan/job state deduplicate normal work. Long lock expiry, overlaps and interruption require end-to-end under load.
- **D-10 — Incomplete profile rebuild. Partially implemented.** Core owns a single projection from marks/policy/confirmation. Full presentation and curriculum/roster change invalidation are incomplete.
- **D-11 — Hard-coded current academic session. Fully implemented.** Imports configure the year, slot and session; scope is validated at DB boundaries. Actual live authorized reference remains an acceptance gate.
- **D-12 — Public record privacy. Partially implemented.** Own-record access is enforced, with pseudonymous opt-in rankings. Faculty disclosure policy remains open.
- **D-13 — Recovery enumeration and brute force. Partially implemented.** Uniform async request for valid-shaped numbers, random 256-bit tokens and route/IP limits. Per-account abuse controls and coverage are incomplete.
- **D-14 — Insecure defaults. Partially implemented.** Production guards, required enablement and environment configuration exist. Full hardened live deployment and internal credentials are open.
- **D-15 — Token revocation/logout. Fully implemented.** Sessions are deleted on logout and password change with idle and absolute expiry.
- **D-16 — Deprecated static storage. Fully implemented.** Current stack uses supported config/Nginx static path, with no deprecated STATICFILES_STORAGE setting found.
- **D-17 — Non-recursive catalogue sync. Partially implemented.** Current scan is recursive and paged. Real provider moves/updates/outage and teaching reconciliation remain open.
- **D-18 — Grace/status scope. Partially implemented.** Policy is versioned, but latest-year applicability is used for historical attempts and official decree scope is unapproved.
- **D-19 — Ranking labels/scope. Partially implemented.** Explicit scope values and competition ranks exist. Labels, actual calendar cohorts and Web ranking UI are incomplete.
- **D-20 — Telegram wizard state and ordering. Partially implemented.** Active commands use durable update ID dedupe and direct actions instead of the older wizard. Complete moderation and scoped operator UX, callback/reply qualification and tests are missing.
- **D-21 — Engineering and imports. Partially implemented.** Migrations, synthetic tests, workflow CI and reference imports exist. Complete live import/rehearsal/acceptance is outstanding.

### All 40 features and 13 epics

Sources [features.json](<../deploy/acceptance/features.json>) · [README.md](<../deploy/acceptance/README.md>).

- **E01 / F01 — Core runtime and ownership. Partially implemented.** Hybrid Django Core and private services work. Record a formal framework decision and prove production isolation. Requirements: FHM-FR-OPS-10 (Fully implemented), NFR-05 (Partially implemented), NFR-MVP-04 (Partially implemented), NFR-MVP-06 (Partially implemented).
- **E01 / F02 — Reference catalogue, curriculum and migration. Partially implemented.** Repeatable catalogue and roles exist; approved catalogue, live cutover and rollback proof remain open. Requirements: FHM-FR-ACA-01 (Fully implemented), FHM-FR-ACA-02 (Fully implemented), FHM-FR-ACA-03 (Fully implemented), FR-OPS-03 (Partially implemented), FR-OPS-07 (Fully implemented), NFR-08 (Partially implemented), NFR-10 (Partially implemented). Repository crosswalk evidence: apps.mvp.tests.test_academic.FacultyReferenceTest.test_repeatable_catalogue_keeps_the_original_study_year_across_offerings.
- **E02 / F03 — Registration and phone proof. Partially implemented.** Verifier contract, format and DB uniqueness exist. Provider and atomic registration/claim journey are incomplete. Requirements: FHM-FR-IDN-01 (Partially implemented), FHM-FR-IDN-02 (Fully implemented), FR-AUTH-01 (Partially implemented), FR-AUTH-02 (Fully implemented), FR-AUTH-03 (Partially implemented), FR-IDN-06 (Fully implemented), FR-IDN-07 (Partially implemented), FR-IDN-08 (Partially implemented), NFR-MVP-02 (Fully implemented). Repository crosswalk evidence: apps.mvp.tests.test_student.StudentAndTelegramTest.test_registration_denies_unapproved_provider_and_consumes_verified_proof_once.
- **E02 / F04 — Login, sessions, profile and recovery. Partially implemented.** Session/reset/profile code exists. Binding lifecycle, live send and parity remain open. Requirements: FHM-FR-IDN-07 (Partially implemented), FR-AUTH-04 (Fully implemented), FR-AUTH-05 (Fully implemented), FR-AUTH-06 (Partially implemented), FR-AUTH-07 (Fully implemented), FR-AUTH-08 (Fully implemented), NFR-14 (Partially implemented).
- **E02 / F05 — Academic record claim and relinking. Partially implemented.** Governed multi-account claim/provisional flow exists. Self-service candidate lookup and verified correction are missing. Requirements: FHM-FR-IDN-03 (Fully implemented), FHM-FR-IDN-04 (Missing), FHM-FR-IDN-05 (Partially implemented), FHM-FR-IDN-08 (Partially implemented), FR-IDN-01 (Missing), FR-IDN-02 (Fully implemented), FR-IDN-03 (Missing), FR-IDN-04 (Fully implemented), FR-IDN-05 (Partially implemented), NFR-MVP-10 (Partially implemented). Repository crosswalk evidence: apps.mvp.tests.test_student.StudentAndTelegramTest.test_two_verified_accounts_can_share_a_record_without_sharing_profile_data.
- **E03 / F06 — Dual Drive access and approved roots. Partially implemented.** Separate scope/identity exists. Approved live Drive roots, references, ACLs and year hierarchy remain open. Requirements: FHM-FR-DRV-01 (Fully implemented), FHM-FR-DRV-02 (Fully implemented), FHM-FR-DRV-03 (Fully implemented), FHM-FR-DRV-04 (Partially implemented), FHM-FR-DRV-05 (Partially implemented), FHM-FR-DRV-06 (Partially implemented), FHM-FR-WCH-05 (Partially implemented), FR-LEC-12 (Fully implemented).
- **E03 / F07 — Polling, classification and scan reconciliation. Partially implemented.** Paged scanning works in code. Missing real move/delete/quota and row-level operational status evidence. Requirements: FHM-FR-WCH-01 (Fully implemented), FHM-FR-WCH-02 (Partially implemented), FHM-FR-WCH-03 (Fully implemented), FHM-FR-WCH-04 (Fully implemented), FHM-FR-WCH-06 (Partially implemented), FHM-FR-WCH-08 (Partially implemented), FHM-FR-WCH-10 (Partially implemented), FHM-FR-WCH-11 (Partially implemented), FHM-FR-WCH-13 (Partially implemented), FHM-FR-WCH-14 (Partially implemented), FR-ING-01 (Partially implemented), FR-LEC-06 (Partially implemented), FR-LEC-11 (Partially implemented), NFR-11 (Partially implemented).
- **E03 / F08 — Source precedence and immutable snapshots. Partially implemented.** Snapshot/ordering are wired. Older source rollback can occur and actual provider race conditions remain open. Requirements: FHM-FR-PUB-07 (Partially implemented), FHM-FR-PUB-08 (Partially implemented), FHM-FR-WCH-07 (Fully implemented), FHM-FR-WCH-09 (Partially implemented), FR-ING-02 (Fully implemented). Repository crosswalk evidence: apps.mvp.tests.test_publication.OfficialMarksTest.test_ac_06_to_09_context_priority_unavailable_and_confirmed_deletion.
- **E03 / F09 — Verified copies, link integrity and withdrawal. Partially implemented.** Copy integrity checks exist. Reconciling/repairing managed copies and governing expiry are incomplete. Requirements: FHM-FR-DRV-07 (Partially implemented), FHM-FR-DRV-08 (Fully implemented), FHM-FR-DRV-09 (Partially implemented), FHM-FR-DRV-10 (Partially implemented), FHM-FR-DRV-11 (Partially implemented), FHM-FR-DRV-12 (Missing), FHM-FR-ING-16 (Partially implemented). Repository crosswalk evidence: apps.mvp.tests.test_publication.OfficialMarksTest.test_extraction_worker_verifies_private_manifest_and_publishes_via_core.
- **E04 / F10 — Source gate and authoritative PDF context. Partially implemented.** Fixed digital profiles extract synthetic inputs. Missing approved layouts and independent profile-to-scope binding. Requirements: FHM-FR-ING-02 (Fully implemented), FHM-FR-ING-03 (Partially implemented), FHM-FR-ING-04 (Partially implemented), FHM-FR-ING-05 (Partially implemented), FHM-FR-ING-07 (Partially implemented), FHM-FR-ING-08 (Partially implemented), FHM-FR-ING-09 (Partially implemented), FHM-FR-ING-10 (Fully implemented), FHM-FR-ING-11 (Fully implemented), FHM-FR-ING-12 (Partially implemented), FHM-FR-ING-15 (Fully implemented), FHM-FR-ING-17 (Fully implemented), FR-ING-03 (Partially implemented), FR-ING-04 (Partially implemented), FR-ING-05 (Fully implemented), NFR-06 (Partially implemented), NFR-12 (Partially implemented). Repository crosswalk evidence: DigitalMarksTests.
- **E04 / F11 — Core-owned jobs and evidence handoff. Partially implemented.** Jobs and checked artifacts exist. Unified transport/progress, error taxonomy and permanent evidence are partial. Requirements: FHM-FR-ING-01 (Fully implemented), FHM-FR-ING-13 (Fully implemented), FHM-FR-ING-14 (Partially implemented), FHM-FR-ING-18 (Partially implemented), FHM-FR-ING-19 (Partially implemented), FHM-FR-ING-20 (Partially implemented), FHM-FR-ING-21 (Fully implemented), FHM-FR-ING-22 (Partially implemented), FR-ING-07 (Partially implemented), FR-ING-11 (Partially implemented). Repository crosswalk evidence: apps.mvp.tests.test_publication.OfficialMarksTest.test_extraction_worker_verifies_private_manifest_and_publishes_via_core.
- **E04 / F12 — Core resolver for year-scoped identity. Partially implemented.** Year-scoped roster resolver exists. Unknown-row candidate review and official roster provenance are incomplete. Requirements: FHM-FR-ING-06 (Partially implemented). Repository crosswalk evidence: apps.mvp.tests.test_publication.OfficialMarksTest.test_ac_01_to_05_and_11_mixed_correction_keeps_fallback_and_provenance, apps.mvp.tests.test_publication.OfficialMarksTest.test_ac_04_same_exam_number_in_another_year_cannot_resolve_the_current_row, apps.mvp.tests.test_academic.FacultyReferenceTest.test_roster_reuses_stable_record_and_rejects_competing_identity_in_one_year.
- **E05 / F13 — Publication scope and official write boundary. Partially implemented.** Atomic, isolated official commit is implemented and concurrency-tested. Source eligibility and real acceptance remain open. Requirements: FHM-FR-PUB-01 (Partially implemented), FHM-FR-PUB-02 (Partially implemented), FHM-FR-PUB-03 (Fully implemented), FHM-FR-PUB-06 (Fully implemented), FHM-FR-PUB-12 (Fully implemented), FR-ING-06 (Partially implemented), NFR-MVP-01 (Partially implemented). Repository crosswalk evidence: apps.mvp.tests.test_publication.ConcurrentPublicationTest.
- **E05 / F14 — Correction fallback, integrity and no-change. Partially implemented.** Current-only finals/fallback work. Component-only changes, durable evidence and complete copy deletion are open. Requirements: FHM-FR-PUB-05 (Partially implemented), FHM-FR-PUB-09 (Fully implemented), FR-ING-08 (Partially implemented), FR-ING-09 (Partially implemented), NFR-MVP-03 (Partially implemented). Repository crosswalk evidence: apps.mvp.tests.test_publication.OfficialMarksTest.test_ac_01_to_05_and_11_mixed_correction_keeps_fallback_and_provenance.
- **E05 / F15 — Pending state and current result visibility. Partially implemented.** Pending/updating is present. Scope enrollment and correct stale-state presentation are incomplete. Requirements: FHM-FR-PUB-04 (Fully implemented), FHM-FR-REP-08 (Partially implemented). Repository crosswalk evidence: apps.mvp.tests.test_publication.OfficialMarksTest.test_ac_10_12_13_and_15_pending_alert_and_refresh_replay.
- **E05 / F16 — Publication impact and guarded recomputation. Partially implemented.** Outbox runs async derivation. Curriculum/policy revision and full dependent views remain incomplete. Requirements: FHM-FR-ACA-13 (Partially implemented), FHM-FR-PUB-10 (Partially implemented), FR-ING-10 (Partially implemented). Repository crosswalk evidence: apps.mvp.tests.test_publication.OfficialMarksTest.test_ac_10_12_13_and_15_pending_alert_and_refresh_replay.
- **E06 / F17 — Policy registry, authority and activation. Partially implemented.** Versioned staging/activation exists. Official evidence, wider precedence, signed overrides and bot policy editor are missing. Requirements: FHM-FR-ACA-10 (Partially implemented), FHM-FR-ACA-11 (Partially implemented), FHM-FR-ACA-15 (Partially implemented), FHM-FR-ADM-05 (Partially implemented), FR-REC-12 (Missing).
- **E06 / F18 — Effective results, attempts and averages. Partially implemented.** Rule engine calculates latest/mean. Historical applicability and official calculation evidence remain open. Requirements: FHM-FR-ACA-04 (Partially implemented), FHM-FR-ACA-05 (Partially implemented), FHM-FR-ACA-06 (Partially implemented), FHM-FR-ACA-07 (Partially implemented), FHM-FR-ACA-14 (Fully implemented), FHM-FR-REP-04 (Partially implemented), FR-REC-03 (Partially implemented), FR-REC-04 (Partially implemented), FR-REC-05 (Partially implemented), FR-REC-06 (Partially implemented). Repository crosswalk evidence: apps.mvp.tests.test_academic.AcademicEvaluationTest.
- **E06 / F19 — Year-end evaluation and assistance. Partially implemented.** Limited assistance/year-end exists. Supplementary, graduation and full authority fixtures are missing. Requirements: FHM-FR-ACA-08 (Fully implemented), FHM-FR-ACA-09 (Partially implemented), FHM-FR-ACA-12 (Partially implemented), FHM-FR-REP-03 (Partially implemented), FR-REC-07 (Partially implemented), FR-REC-08 (Partially implemented). Repository crosswalk evidence: apps.mvp.tests.test_academic.AcademicEvaluationTest.
- **E07 / F20 — Shared Web and Telegram application journeys. Partially implemented.** Web and private bot work together. Full journey/parity, accessibility and Arabic localization remain open. Requirements: FHM-FR-IDN-06 (Partially implemented), FHM-FR-REP-07 (Partially implemented), NFR-02 (Partially implemented), NFR-09 (Partially implemented). Repository crosswalk evidence: apps.mvp.tests.test_student.StudentAndTelegramTest.test_guest_sees_arabic_portal_and_cannot_read_report.
- **E07 / F21 — Privacy-safe search and academic profile. Partially implemented.** Owned search/profile exists. Broader permitted candidate search, chart, richer dashboard and controls are incomplete. Requirements: FHM-FR-REP-01 (Partially implemented), FHM-FR-REP-02 (Partially implemented), FR-REC-01 (Partially implemented), FR-REC-02 (Fully implemented), FR-REC-09 (Partially implemented), FR-REC-10 (Missing), FR-REC-11 (Partially implemented), FR-SRCH-01 (Partially implemented), FR-SRCH-02 (Partially implemented), FR-SRCH-03 (Partially implemented), FR-SRCH-04 (Partially implemented), FR-SRCH-05 (Partially implemented), FR-SRCH-06 (Fully implemented).
- **E07 / F22 — Honour boards and rankings. Partially implemented.** Ranks are feature-gated and pseudonymous. Calendar cohorts, official ranking rules and Web UI remain open. Requirements: FHM-FR-REP-05 (Partially implemented), FR-RANK-01 (Partially implemented), FR-RANK-02 (Partially implemented), FR-RANK-03 (Partially implemented), FR-RANK-04 (Partially implemented).
- **E07 / F23 — Arabic mark notices and transcripts. Partially implemented.** Owned RTL PDFs render. No progress charts and full Arabic official format/visual evidence is missing. Requirements: FHM-FR-REP-06 (Partially implemented), FR-DOC-01 (Fully implemented), FR-DOC-02 (Partially implemented), FR-DOC-03 (Missing), FR-DOC-04 (Partially implemented), NFR-MVP-08 (Partially implemented). Repository crosswalk evidence: apps.mvp.tests.test_student.StudentAndTelegramTest.test_guest_sees_arabic_portal_and_cannot_read_report, deploy/acceptance/rtl_report_fixture.py.
- **E08 / F24 — Faculty material publication and archives. Partially implemented.** Faculty copies and version rows exist. No complete current/archive navigation/lifecycle or live provider proof. Requirements: FHM-FR-CON-01 (Partially implemented), FHM-FR-CON-02 (Fully implemented), FHM-FR-CON-03 (Partially implemented), FR-LEC-07 (Fully implemented), FR-LEC-08 (Partially implemented), FR-LEC-09 (Partially implemented), FR-LEC-10 (Partially implemented). Repository crosswalk evidence: apps.mvp.tests.test_content.ContentTest.test_guide_cites_only_verified_material_and_withdrawal_removes_it.
- **E08 / F25 — Library tree, search, preview and download. Partially implemented.** Filters/paging and verified download exist. Browse tree and preview/parity remain incomplete. Requirements: FHM-FR-CON-04 (Partially implemented), FR-LEC-01 (Partially implemented), FR-LEC-02 (Partially implemented), FR-LEC-03 (Partially implemented), FR-LEC-04 (Fully implemented), FR-LEC-05 (Partially implemented), NFR-07 (Partially implemented). Repository crosswalk evidence: apps.mvp.tests.test_content.ContentTest.test_guide_cites_only_verified_material_and_withdrawal_removes_it.
- **E09 / F26 — Contribution intake, moderation and takedown. Partially implemented.** Staff review, scanner and withdrawal gates exist. Missing moderation/report queue, approved scanner and lifecycle proof. Requirements: FHM-FR-ADM-04 (Partially implemented), FHM-FR-CON-05 (Partially implemented), FHM-FR-CON-06 (Partially implemented), FHM-FR-CON-07 (Partially implemented), FHM-FR-CON-10 (Partially implemented), FR-COM-01 (Partially implemented), FR-COM-02 (Partially implemented), FR-COM-03 (Partially implemented), FR-COM-04 (Missing), FR-COM-08 (Partially implemented), NFR-MVP-05 (Fully implemented).
- **E09 / F27 — Educational software directory and curated Zanqa. Partially implemented.** Course software links and Zanqa exist. Structured descriptions, curation and withdrawal remain incomplete. Requirements: FHM-FR-CON-08 (Partially implemented), FHM-FR-CON-09 (Partially implemented), FR-COM-05 (Partially implemented), FR-COM-06 (Partially implemented).
- **E10 / F28 — Guide requests, retrieval and grounded generation. Partially implemented.** Source-pinned extractive guidance exists. Approved generative study plan and scope model are missing. Requirements: FHM-FR-AI-01 (Partially implemented), FHM-FR-AI-02 (Partially implemented), FHM-FR-AI-03 (Partially implemented), FHM-FR-AI-05 (Partially implemented), FHM-FR-AI-09 (Fully implemented), FHM-FR-AI-11 (Partially implemented), FR-COM-07 (Partially implemented), NFR-16 (Partially implemented). Repository crosswalk evidence: apps.mvp.tests.test_content.ContentTest.test_guide_cites_only_verified_material_and_withdrawal_removes_it, GroundedGuideTests.
- **E10 / F29 — Isolated AI service, safeguards and quotas. Partially implemented.** Private bounded service and fallback exist. Approved model and evaluation/operational controls remain open. Requirements: FHM-FR-AI-04 (Fully implemented), FHM-FR-AI-06 (Partially implemented), FHM-FR-AI-07 (Partially implemented), FHM-FR-AI-08 (Partially implemented), FHM-FR-AI-10 (Partially implemented), FHM-FR-OPS-09 (Fully implemented). Repository crosswalk evidence: GroundedGuideTests.
- **E11 / F30 — Telegram transport and fail-closed security. Partially implemented.** Verified private webhook exists. Production install/remove, local MVP polling parity and real provider evidence are partial. Requirements: FHM-FR-ADM-01 (Fully implemented), FHM-FR-ADM-11 (Fully implemented), FR-ADM-07 (Fully implemented), FR-ADM-08 (Partially implemented), FR-ADM-09 (Partially implemented), FR-ADM-10 (Fully implemented), FR-OPS-04 (Partially implemented), FR-OPS-05 (Partially implemented), NFR-03 (Partially implemented). Repository crosswalk evidence: apps.mvp.tests.test_student.StudentAndTelegramTest.test_webhook_requires_configured_secret_and_durably_deduplicates.
- **E11 / F31 — Admin roles, recovery and operator console. Partially implemented.** Scoped roles/commands and recovery quorum exist. Admin source, user list, help, scoped rescan and onboarding remain open. Requirements: FHM-FR-ADM-02 (Fully implemented), FHM-FR-ADM-03 (Fully implemented), FHM-FR-ADM-06 (Partially implemented), FHM-FR-ADM-07 (Partially implemented), FHM-FR-ADM-10 (Partially implemented), FHM-FR-ADM-12 (Missing), FHM-FR-PUB-11 (Partially implemented), FHM-FR-WCH-12 (Missing), FR-ADM-04 (Missing), FR-ADM-05 (Missing), FR-ADM-06 (Fully implemented), FR-OPS-06 (Fully implemented).
- **E11 / F32 — Registration audit and operational alerts. Partially implemented.** Sanitized alerts and delivery state exist. Operator audit/status and full live acceptance are incomplete. Requirements: FHM-FR-ADM-08 (Partially implemented), FHM-FR-ADM-09 (Partially implemented), FR-ADM-02 (Fully implemented), FR-ADM-03 (Partially implemented), NFR-13 (Partially implemented). Repository crosswalk evidence: apps.mvp.tests.test_publication.OfficialMarksTest.test_ac_14_unknown_telegram_delivery_requires_manual_resend.
- **E12 / F33 — Operations and Redis queue. Partially implemented.** Redis and PostgreSQL durable records exist. Unified operations state, aging and priority remain partial. Requirements: FHM-FR-OPS-01 (Partially implemented), FHM-FR-OPS-03 (Fully implemented), FHM-FR-OPS-07 (Partially implemented), FHM-FR-OPS-08 (Partially implemented).
- **E12 / F34 — Transactional Outbox and effect-aware delivery. Partially implemented.** Transactional internal event/outbox and receipts are implemented. Full multi-service failure acceptance is open. Requirements: FHM-FR-OPS-02 (Fully implemented), FHM-FR-OPS-04 (Fully implemented). Repository crosswalk evidence: apps.mvp.tests.test_publication.ConcurrentPublicationTest, apps.mvp.tests.test_publication.OfficialMarksTest.test_ac_10_12_13_and_15_pending_alert_and_refresh_replay.
- **E12 / F35 — Checkpoint, unknown result and safe replay. Partially implemented.** Lease and replay locks exist. Checkpoint reuse, operator reconciliation and failure injection are incomplete. Requirements: FHM-FR-OPS-05 (Partially implemented), FHM-FR-OPS-06 (Partially implemented).
- **E12 / F36 — Deployable topology, security and observability. Partially implemented.** Compose, permissions, readiness and basic status exist. Live TLS/identity/observability qualification is open. Requirements: FHM-FR-OPS-11 (Partially implemented), FHM-FR-OPS-12 (Partially implemented), FHM-FR-OPS-15 (Partially implemented), FR-OPS-01 (Fully implemented), FR-OPS-02 (Partially implemented), NFR-04 (Unverified).
- **E12 / F37 — Backup, retention and recovery fencing. Partially implemented.** Encrypted backup script and hold/checkpoint exist. Offsite running cadence, retention and signed restore are missing. Requirements: FHM-FR-OPS-13 (Partially implemented), FHM-FR-OPS-14 (Partially implemented), NFR-15 (Partially implemented), NFR-MVP-07 (Partially implemented). Repository crosswalk evidence: apps.mvp.tests.test_student.StudentAndTelegramTest.test_recovery_hold_blocks_reads_and_webhook_ingress.
- **E12 / F38 — Performance and availability qualification. Unverified.** Capacity, availability and real load are unverified. Requirements: FHM-FR-OPS-16 (Unverified), NFR-01 (Unverified).
- **E13 / F39 — Executable traceability and full-MVP regression. Partially implemented.** All requirement IDs are indexed and 23 tests ran. Full positive/negative release evidence is missing. Requirements: NFR-MVP-09 (Partially implemented). Repository crosswalk evidence: .github/workflows/mvp-core.yml.
- **E13 / F40 — Official marks pilot and staged MVP release. Unverified.** Official pilot and wider documented release sign-off are unverified.

### All 64 historical user stories

Sources [ITE_Refined_Product_Backlog_v0_1.xlsx](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/04_Historical_References_Superseded/ITE_Refined_Product_Backlog_v0_1.xlsx>) · [01_Faheem_SRS_Requirements.pdf](<../docs/Faheem_MVP_All_PDFs_v2/01_Faheem_SRS_Requirements.pdf>).

- **AUTH-01 — Register an account. Partially implemented.** Active equivalent FR-AUTH-01. Web and API create an account atomically after verified proof and issue a session. Linking is a separate supervised step, and an approved live verifier is still required.
- **AUTH-02 — Enter my phone in any common format. Superseded or inapplicable.** International prefixes and arbitrary formats from the legacy workbook were superseded by canonical Syrian 09xxxxxxxx with Arabic digit normalization. See FR-AUTH-02.
- **AUTH-03 — Have my real name validated. Partially implemented.** Active equivalent FR-AUTH-03. Registration validates 2–10 letter or mark words and keeps display name. There is no bounded candidate journey tied to the submitted name.
- **AUTH-04 — Log in. Fully implemented.** Active equivalent FR-AUTH-04. Web/API provide hashed-password authentication, revocable tokens, route rate limits and a common rejection for unknown phone or wrong password.
- **AUTH-05 — Stay signed in. Fully implemented.** Active equivalent FR-AUTH-05. Hashed token storage, configurable idle and absolute expiry, logout and credential-change invalidation are wired.
- **AUTH-06 — Request a password-reset code. Partially implemented.** Active equivalent FR-AUTH-06. An encrypted queued request gives a uniform response and sends a ten-minute random code only to a bound chat. No per-account resend cooldown or reliable delivery status for the user.
- **AUTH-07 — Reset my password with the code. Fully implemented.** Active equivalent FR-AUTH-07. Reset locks and consumes the challenge, changes the hash, revokes sessions and unused challenges, and audits in one transaction.
- **AUTH-08 — View my profile. Fully implemented.** Active equivalent FR-AUTH-08. The current account’s ID, display name, phone and creation time come from authenticated account ownership. Telegram displays the personal name.
- **IDN-01 — See records that look like mine. Missing.** Active equivalent FR-IDN-01. No candidate list exists. The supervised invitation starts with a record ID already established by staff.
- **IDN-02 — Link my account to my record. Fully implemented.** Active equivalent FR-IDN-02. An account-bound one-time invitation and staff approval gate the claim. v2 permits a verified record to have multiple accounts and does not require first-signup exclusivity.
- **SRCH-01 — Search by name. Partially implemented.** Active equivalent FR-SRCH-01. Uses Arabic normalization and prefix matching on the signed-in user’s record. No authorized multi-record lookup or ranked and paginated search journey.
- **SRCH-02 — Search by seat number. Partially implemented.** Active equivalent FR-SRCH-02. Exact canonical number lookup requires year and ownership. Broader approved academic search, UI and result disclosure policy are outstanding.
- **SRCH-03 — Filter by academic year or course. Partially implemented.** Active equivalent FR-SRCH-03. Own grade reads support course and year. Record search has no course filter and only uses year when given an exam number.
- **SRCH-04 — See one result per real student. Partially implemented.** Active equivalent FR-SRCH-04. Own-record search returns at most one canonical record through the unique active link. No wider identity-equivalence and audited merge/split flow exists.
- **SRCH-05 — See a rich result card. Partially implemented.** Active equivalent FR-SRCH-05. Own-record search returns official name, ID and provenance. No configurable permitted identity context, course/year card or dedicated Web/Telegram search view.
- **SRCH-06 — See clean, correctly spelled names. Fully implemented.** Active equivalent FR-SRCH-06. Separate normalized and official roster spelling are stored, and matching normalizes Arabic without rewriting official names.
- **REC-01 — Open a student's career summary. Partially implemented.** Active equivalent FR-REC-01. Owned record, official attempts and projection share one service. Full profile presentation, source attribution, and applicable rule version are absent from student channels.
- **REC-02 — See my record year by year. Fully implemented.** Active equivalent FR-REC-02. The owned results query reads across calendar years and sessions, and Web groups by year. Per-course canonical identity is preserved across offerings.
- **REC-03 — See how many attempts each course took. Partially implemented.** Active equivalent FR-REC-03. Projection counts numeric rows per canonical course. This includes ineligible sessions, excludes non-numeric attempts indiscriminately, and lacks full UI presentation.
- **REC-04 — See my remaining (carried) courses. Partially implemented.** Active equivalent FR-REC-04. Projection deduplicates by course. The student-facing full list and rule/absence eligibility remain incomplete.
- **REC-05 — See courses I never sat. Partially implemented.** Active equivalent FR-REC-05. Computes a list against an imported department curriculum from the available grades. Full verified curriculum, enrollment/completeness reconciliation and student rendering are missing.
- **REC-06 — See my annual and cumulative average. Partially implemented.** Active equivalent FR-REC-06. Two-decimal simple means and null empty averages exist. Policy must be authorized, policy selection across years is incomplete, and Web displays only the cumulative value.
- **REC-07 — Get a verdict on my academic status. Partially implemented.** Active equivalent FR-REC-07. Pending and pass/promoted/fail exist. Full rule states, cited applicable version and per-year outcomes are missing.
- **REC-08 — Know if I qualify for grace marks. Partially implemented.** Active equivalent FR-REC-08. Bounded assistance can change outcomes without changing marks. Verified decree, applicability and student-facing explanation are missing.
- **REC-09 — See my best and worst marks. Partially implemented.** Active equivalent FR-REC-09. The API returns maxima and minima for its selected attempt filter. No automatic yearly extrema view or agreed eligible-attempt scope.
- **REC-10 — See a progress chart. Missing.** Active equivalent FR-REC-10. No chart or comparable progression visualization in API consumers, Web, Telegram or PDF.
- **REC-11 — Look up a course mark quickly. Partially implemented.** Active equivalent FR-REC-11. The API supports course/year filters and Web has scope-specific reports. No dedicated Telegram course lookup, full provenance or equivalent student controls.
- **RANK-01 — See the honour board of a study year. Partially implemented.** Active equivalent FR-RANK-01. A gated anonymous Study Year query returns latest fresh evaluated averages with competition ties. Calendar-year cohort, approval, rank acceptance and Web view are absent.
- **RANK-02 — Filter years 4–5 by department. Partially implemented.** Active equivalent FR-RANK-02. Department/year filters exist. Confirmed faculty eligibility, cohort definition and channel-complete presentation are missing.
- **RANK-03 — See all years at once. Partially implemented.** Active equivalent FR-RANK-03. A guarded top-50 cumulative query works for current evaluated records. Official eligibility and tie/disclosure policies, Web UI and verification remain open.
- **RANK-04 — See the top students of each course. Partially implemented.** Active equivalent FR-RANK-04. Exact publication scope and numeric rank exist. Course ranking is restricted by an unrelated completed year-end projection, with governance and UI unfinished.
- **DOC-01 — Download a single-course result notice. Fully implemented.** Active equivalent FR-DOC-01. A student can open a single owned publication scope and download its generated Arabic RTL result notice.
- **DOC-02 — Download my full academic transcript. Partially implemented.** Active equivalent FR-DOC-02. On-demand grouped HTML/PDF uses owned marks. Full academic status, complete provenance and acceptance of the report format are outstanding.
- **DOC-03 — See charts in my transcript. Missing.** Active equivalent FR-DOC-03. No report progress/trend chart is rendered.
- **DOC-04 — Read Arabic correctly in PDFs. Partially implemented.** Active equivalent FR-DOC-04. WeasyPrint path, Arabic fonts and regression fixture exist. The checkout records one Compose Arabic extraction check. Comprehensive print, font, layout, keyboard/screen-reader and supported-document acceptance remains open.
- **LEC-01 — Browse lectures as a tree. Partially implemented.** Active equivalent FR-LEC-01. Flat, deterministic filtered catalogue and per-course Telegram listing work. The navigable Study Year → course → lecture tree is absent.
- **LEC-02 — List available lecture years. Partially implemented.** Active equivalent FR-LEC-02. Canonical original and calendar year filters exist in Web/API. No complete archive navigator or Telegram year selection.
- **LEC-03 — List subjects of a year. Partially implemented.** Active equivalent FR-LEC-03. Catalogue scopes to stable course. Full department/semester navigation, Material Type detail and Telegram discovery are absent.
- **LEC-04 — Find lecture files. Fully implemented.** Active equivalent FR-LEC-04. Searches normalized title in course/year context, uses stable sorting and deterministic page limits.
- **LEC-05 — Open or download a lecture. Partially implemented.** Active equivalent FR-LEC-05. Web streams a checksum- and ACL-verified managed PDF. Inline preview UX and full parity and provider-outage acceptance are missing.
- **LEC-06 — Refresh the lecture catalogue. Partially implemented.** Active equivalent FR-LEC-06. Scheduler scans and calls official teaching publish. Revision and removal propagation, scan failure detail and provider behavior remain incomplete.
- **ING-01 — Import new results automatically. Partially implemented.** Active equivalent FR-ING-01. Configured Faculty roots feed a scheduler and publish worker. A real official corpus, provider approval and scope staging are outstanding.
- **ING-02 — Process each file only once. Fully implemented.** Active equivalent FR-ING-02. Per-file digest, immutable snapshot reference and separate provider observations deduplicate repeat bytes in the normal path.
- **ING-03 — Identify course and year from the file name. Superseded or inapplicable.** Filename-only guessing and implicit course creation are superseded by approved course/year/session evidence. Current profile-to-scope binding remains partial. See FR-ING-03.
- **ING-04 — Extract marks from result tables. Partially implemented.** Active equivalent FR-ING-04. Digital position profiles distinguish final mark, components, zero and absence. No approved official layouts/corpus or robust layout variation support.
- **ING-05 — Avoid duplicate marks. Fully implemented.** Active equivalent FR-ING-05. Same-record conflicts do not replace a reliable mark, matching duplicates deduplicate, and the database enforces one current grade per scope/record.
- **ING-06 — Refresh affected student profiles. Partially implemented.** Active equivalent FR-ING-06. Validated worker feeds Core and refreshes derived state. Some source-choice, row evidence, managed retention and official policy gaps remain.
- **ING-07 — Trigger an import manually. Partially implemented.** Active equivalent FR-ING-07. Telegram can pause and resume an existing job. No explicit repeat of terminal parsing after an internal correction or scope-level rescan command.
- **ADM-01 — Get an e-mail for every new registration. Superseded or inapplicable.** Registration email is historical. The active recipient-scoped Telegram notification is implemented under FR-ADM-02.
- **ADM-02 — Get a Telegram alert for every new registration. Fully implemented.** Active equivalent FR-ADM-02. Registration writes a sanitized outbox event with a qualified recipient and deduplicated delivery path. Provider-live verification is separate.
- **ADM-03 — Keep a registration log. Partially implemented.** Active equivalent FR-ADM-03. Security ledger records registration without credentials. No authorized Telegram ledger query, pagination or defined full retention.
- **ADM-04 — Get help from the admin bot. Missing.** Active equivalent FR-ADM-04. Generic fallback describes student results and profile. No Admin/Super Admin help or permissions-aware command catalogue.
- **ADM-05 — List registered users (password protected). Missing.** Active equivalent FR-ADM-05. No Telegram list-users feature with redaction and pagination.
- **ADM-06 — See system statistics. Fully implemented.** Active equivalent FR-ADM-06. The operations scope gates counts of accounts and processing jobs, plus a redacted health command.
- **ADM-07 — Get guidance for unknown messages. Fully implemented.** Active equivalent FR-ADM-07. Unknown text gets Arabic help and unauthenticated private-command eligibility is enforced.
- **ADM-08 — Register or remove the bot webhook. Partially implemented.** Active equivalent FR-ADM-08. Installation, configured secret and durable deduplication are implemented. The current operations command has no webhook remove/disable action.
- **ADM-09 — Run the bot locally in polling mode. Partially implemented.** Active equivalent FR-ADM-09. HTTPS installation and local legacy polling entry point exist. No dedicated current-MVP durable polling ingestion mode or live webhook proof.
- **ADM-10 — Check the webhook endpoint. Fully implemented.** Active equivalent FR-ADM-10. The operations CLI can install and fetch webhook status and pending count. Wider deployment evidence is tracked under operations.
- **OPS-01 — Check that the API is online. Fully implemented.** Active equivalent FR-OPS-01. Separate /up and /api/v1/health/ready routes exist. Readiness checks PostgreSQL and the recovery hold.
- **OPS-02 — Deploy to a cloud platform. Partially implemented.** Active equivalent FR-OPS-02. Compose, internal networks, Nginx and worker/migration assets exist. Staging HTTPS, deployed health, rollback and operating approval are open.
- **OPS-03 — Start with the preloaded data. Partially implemented.** Active equivalent FR-OPS-03. Repeatable authoritative reference/roster imports and checksums exist. No complete approved Faculty dataset, end-to-end reconciliation or legacy-data migration evidence.
- **OPS-04 — Configure through environment variables. Partially implemented.** Active equivalent FR-OPS-04. PostgreSQL required in production, debug-only legacy paths and secure cookie defaults. Development/default credential handling, proxy trust and full live provisioning need release evidence.
- **OPS-05 — Protect the API from abuse. Partially implemented.** Active equivalent FR-OPS-05. DB-backed IP burst limits and ownership checks exist. Approved per-account/phone/session quotas, distributed trusted-proxy qualification and negative coverage are incomplete.
- **OPS-06 — Use the Django admin console. Superseded or inapplicable.** The historical Django Admin console is superseded by Telegram-only administration. See FR-OPS-06.

## Documentation inventory

The paths below cover every file observed under docs/. A repeat reference indicates byte identity. Differently encoded PDF exports may also contain identical extracted text.


### Root

- [Faheem Backend Requirements Audit.pdf](<../docs/Faheem Backend Requirements Audit.pdf>) · 37 pages

### Faheem_Documentation_Package_1.0v

- [Faheem_Documentation_Package_1.0v/01_Requirements_Architecture_and_Planning/Faheem_MVP_Full_Specification_v2_Arabic_RTL.pdf](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/01_Requirements_Architecture_and_Planning/Faheem_MVP_Full_Specification_v2_Arabic_RTL.pdf>) · 188 pages
- [Faheem_Documentation_Package_1.0v/01_Requirements_Architecture_and_Planning/Individual_PDFs/00_Faheem_Document_Guide.pdf](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/01_Requirements_Architecture_and_Planning/Individual_PDFs/00_Faheem_Document_Guide.pdf>) · 5 pages
- [Faheem_Documentation_Package_1.0v/01_Requirements_Architecture_and_Planning/Individual_PDFs/01_Faheem_SRS_Requirements.pdf](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/01_Requirements_Architecture_and_Planning/Individual_PDFs/01_Faheem_SRS_Requirements.pdf>) · 57 pages
- [Faheem_Documentation_Package_1.0v/01_Requirements_Architecture_and_Planning/Individual_PDFs/02_Faheem_Business_Rules.pdf](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/01_Requirements_Architecture_and_Planning/Individual_PDFs/02_Faheem_Business_Rules.pdf>) · 11 pages
- [Faheem_Documentation_Package_1.0v/01_Requirements_Architecture_and_Planning/Individual_PDFs/03_Faheem_Architecture_and_TDR.pdf](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/01_Requirements_Architecture_and_Planning/Individual_PDFs/03_Faheem_Architecture_and_TDR.pdf>) · 18 pages
- [Faheem_Documentation_Package_1.0v/01_Requirements_Architecture_and_Planning/Individual_PDFs/04_Faheem_Data_Model_ERD.pdf](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/01_Requirements_Architecture_and_Planning/Individual_PDFs/04_Faheem_Data_Model_ERD.pdf>) · 37 pages
- [Faheem_Documentation_Package_1.0v/01_Requirements_Architecture_and_Planning/Individual_PDFs/05_Faheem_Security_Quality_Release.pdf](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/01_Requirements_Architecture_and_Planning/Individual_PDFs/05_Faheem_Security_Quality_Release.pdf>) · 9 pages
- [Faheem_Documentation_Package_1.0v/01_Requirements_Architecture_and_Planning/Individual_PDFs/06_Faheem_Sprint_Backlog.pdf](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/01_Requirements_Architecture_and_Planning/Individual_PDFs/06_Faheem_Sprint_Backlog.pdf>) · 39 pages
- [Faheem_Documentation_Package_1.0v/01_Requirements_Architecture_and_Planning/Individual_PDFs/07_Faheem_Decisions_and_Open_Issues.pdf](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/01_Requirements_Architecture_and_Planning/Individual_PDFs/07_Faheem_Decisions_and_Open_Issues.pdf>) · 12 pages
- [Faheem_Documentation_Package_1.0v/02_Detailed_Software_Design/Faheem_Detailed_Design_v0_1.pdf](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/02_Detailed_Software_Design/Faheem_Detailed_Design_v0_1.pdf>) · 96 pages
- [Faheem_Documentation_Package_1.0v/02_Detailed_Software_Design/Individual_PDFs/00_DSD_Reader_Guide.pdf](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/02_Detailed_Software_Design/Individual_PDFs/00_DSD_Reader_Guide.pdf>) · 5 pages
- [Faheem_Documentation_Package_1.0v/02_Detailed_Software_Design/Individual_PDFs/01_DSD_Core_Architecture.pdf](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/02_Detailed_Software_Design/Individual_PDFs/01_DSD_Core_Architecture.pdf>) · 9 pages
- [Faheem_Documentation_Package_1.0v/02_Detailed_Software_Design/Individual_PDFs/02_DSD_Google_Drive_Synchronization.pdf](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/02_Detailed_Software_Design/Individual_PDFs/02_DSD_Google_Drive_Synchronization.pdf>) · 9 pages
- [Faheem_Documentation_Package_1.0v/02_Detailed_Software_Design/Individual_PDFs/03_DSD_Ingestion_Identity_PDF.pdf](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/02_Detailed_Software_Design/Individual_PDFs/03_DSD_Ingestion_Identity_PDF.pdf>) · 11 pages
- [Faheem_Documentation_Package_1.0v/02_Detailed_Software_Design/Individual_PDFs/04_DSD_Academic_Rules_Publication.pdf](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/02_Detailed_Software_Design/Individual_PDFs/04_DSD_Academic_Rules_Publication.pdf>) · 9 pages
- [Faheem_Documentation_Package_1.0v/02_Detailed_Software_Design/Individual_PDFs/05_DSD_Interfaces_AI_Operations.pdf](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/02_Detailed_Software_Design/Individual_PDFs/05_DSD_Interfaces_AI_Operations.pdf>) · 10 pages
- [Faheem_Documentation_Package_1.0v/02_Detailed_Software_Design/Individual_PDFs/06_DSD_Contracts_Tests_Sprints.pdf](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/02_Detailed_Software_Design/Individual_PDFs/06_DSD_Contracts_Tests_Sprints.pdf>) · 10 pages
- [Faheem_Documentation_Package_1.0v/02_Detailed_Software_Design/Individual_PDFs/07_DSD_Traceability_Matrix.pdf](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/02_Detailed_Software_Design/Individual_PDFs/07_DSD_Traceability_Matrix.pdf>) · 33 pages
- [Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/01_context.svg](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/01_context.svg>)
- [Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/02_drive_sync.svg](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/02_drive_sync.svg>)
- [Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/03_storage_lifecycle.svg](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/03_storage_lifecycle.svg>)
- [Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/04_ingestion_pipeline.svg](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/04_ingestion_pipeline.svg>)
- [Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/05_identity_resolution.svg](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/05_identity_resolution.svg>)
- [Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/06_publication.svg](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/06_publication.svg>)
- [Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/07_operation_states.svg](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/07_operation_states.svg>)
- [Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/08_ingestion_states.svg](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/08_ingestion_states.svg>)
- [Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/09_academic_calculation.svg](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/09_academic_calculation.svg>)
- [Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/10_year_end_states.svg](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/10_year_end_states.svg>)
- [Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/11_telegram_flows.svg](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/11_telegram_flows.svg>)
- [Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/12_outbox_recovery.svg](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/12_outbox_recovery.svg>)
- [Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/13_seq_drive.png](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/13_seq_drive.png>)
- [Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/14_seq_publication.png](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/14_seq_publication.png>)
- [Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Markdown/00_DSD_Reader_Guide.md](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Markdown/00_DSD_Reader_Guide.md>)
- [Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Markdown/01_DSD_Core_Architecture.md](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Markdown/01_DSD_Core_Architecture.md>)
- [Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Markdown/02_DSD_Google_Drive_Synchronization.md](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Markdown/02_DSD_Google_Drive_Synchronization.md>)
- [Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Markdown/03_DSD_Ingestion_Identity_PDF.md](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Markdown/03_DSD_Ingestion_Identity_PDF.md>)
- [Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Markdown/04_DSD_Academic_Rules_Publication.md](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Markdown/04_DSD_Academic_Rules_Publication.md>)
- [Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Markdown/05_DSD_Interfaces_AI_Operations.md](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Markdown/05_DSD_Interfaces_AI_Operations.md>)
- [Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Markdown/06_DSD_Contracts_Tests_Sprints.md](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Markdown/06_DSD_Contracts_Tests_Sprints.md>)
- [Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Markdown/07_DSD_Traceability_Matrix.md](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Markdown/07_DSD_Traceability_Matrix.md>)
- [Faheem_Documentation_Package_1.0v/04_Historical_References_Superseded/ITE_Marks_Portal_SRS_v1.1.docx](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/04_Historical_References_Superseded/ITE_Marks_Portal_SRS_v1.1.docx>)
- [Faheem_Documentation_Package_1.0v/04_Historical_References_Superseded/ITE_Marks_Portal_User_Stories.pdf](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/04_Historical_References_Superseded/ITE_Marks_Portal_User_Stories.pdf>) · 30 pages
- [Faheem_Documentation_Package_1.0v/04_Historical_References_Superseded/ITE_Refined_Product_Backlog_v0_1.xlsx](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/04_Historical_References_Superseded/ITE_Refined_Product_Backlog_v0_1.xlsx>)
- [Faheem_Documentation_Package_1.0v/04_Historical_References_Superseded/ITE_SRS_v1_0(1).pdf](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/04_Historical_References_Superseded/ITE_SRS_v1_0(1).pdf>) · 12 pages
- [Faheem_Documentation_Package_1.0v/MANIFEST_SHA256.csv](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/MANIFEST_SHA256.csv>)
- [Faheem_Documentation_Package_1.0v/README_AR.md](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/README_AR.md>)

### Faheem_Download_All_Documents

- [00_Faheem_Document_Guide.pdf](<../docs/Faheem_Download_All_Documents/00_Faheem_Document_Guide.pdf>) · 4 pages
- [01_Faheem_SRS_Requirements.pdf](<../docs/Faheem_Download_All_Documents/01_Faheem_SRS_Requirements.pdf>) · 30 pages
- [02_Faheem_Business_Rules.pdf](<../docs/Faheem_Download_All_Documents/02_Faheem_Business_Rules.pdf>) · 8 pages
- [03_Faheem_Architecture_and_TDR.pdf](<../docs/Faheem_Download_All_Documents/03_Faheem_Architecture_and_TDR.pdf>) · 8 pages
- [04_Faheem_Data_Model_ERD.pdf](<../docs/Faheem_Download_All_Documents/04_Faheem_Data_Model_ERD.pdf>) · 34 pages
- [05_Faheem_Security_Quality_Release.pdf](<../docs/Faheem_Download_All_Documents/05_Faheem_Security_Quality_Release.pdf>) · 7 pages
- [06_Faheem_Sprint_Backlog.pdf](<../docs/Faheem_Download_All_Documents/06_Faheem_Sprint_Backlog.pdf>) · 29 pages
- [07_Faheem_Decisions_and_Open_Issues.pdf](<../docs/Faheem_Download_All_Documents/07_Faheem_Decisions_and_Open_Issues.pdf>) · 11 pages
- [Faheem_Complete_Arabic_RTL.pdf](<../docs/Faheem_Download_All_Documents/Faheem_Complete_Arabic_RTL.pdf>) · 131 pages

### Faheem_DSD_Complete_Pack_v0_1

- [diagrams/01_context.svg](<../docs/Faheem_DSD_Complete_Pack_v0_1/diagrams/01_context.svg>) · same bytes as [Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/01_context.svg](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/01_context.svg>)
- [diagrams/02_drive_sync.svg](<../docs/Faheem_DSD_Complete_Pack_v0_1/diagrams/02_drive_sync.svg>) · same bytes as [Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/02_drive_sync.svg](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/02_drive_sync.svg>)
- [diagrams/03_storage_lifecycle.svg](<../docs/Faheem_DSD_Complete_Pack_v0_1/diagrams/03_storage_lifecycle.svg>) · same bytes as [Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/03_storage_lifecycle.svg](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/03_storage_lifecycle.svg>)
- [diagrams/04_ingestion_pipeline.svg](<../docs/Faheem_DSD_Complete_Pack_v0_1/diagrams/04_ingestion_pipeline.svg>) · same bytes as [Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/04_ingestion_pipeline.svg](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/04_ingestion_pipeline.svg>)
- [diagrams/05_identity_resolution.svg](<../docs/Faheem_DSD_Complete_Pack_v0_1/diagrams/05_identity_resolution.svg>) · same bytes as [Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/05_identity_resolution.svg](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/05_identity_resolution.svg>)
- [diagrams/06_publication.svg](<../docs/Faheem_DSD_Complete_Pack_v0_1/diagrams/06_publication.svg>) · same bytes as [Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/06_publication.svg](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/06_publication.svg>)
- [diagrams/07_operation_states.svg](<../docs/Faheem_DSD_Complete_Pack_v0_1/diagrams/07_operation_states.svg>) · same bytes as [Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/07_operation_states.svg](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/07_operation_states.svg>)
- [diagrams/08_ingestion_states.svg](<../docs/Faheem_DSD_Complete_Pack_v0_1/diagrams/08_ingestion_states.svg>) · same bytes as [Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/08_ingestion_states.svg](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/08_ingestion_states.svg>)
- [diagrams/09_academic_calculation.svg](<../docs/Faheem_DSD_Complete_Pack_v0_1/diagrams/09_academic_calculation.svg>) · same bytes as [Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/09_academic_calculation.svg](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/09_academic_calculation.svg>)
- [diagrams/10_year_end_states.svg](<../docs/Faheem_DSD_Complete_Pack_v0_1/diagrams/10_year_end_states.svg>) · same bytes as [Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/10_year_end_states.svg](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/10_year_end_states.svg>)
- [diagrams/11_telegram_flows.svg](<../docs/Faheem_DSD_Complete_Pack_v0_1/diagrams/11_telegram_flows.svg>) · same bytes as [Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/11_telegram_flows.svg](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/11_telegram_flows.svg>)
- [diagrams/12_outbox_recovery.svg](<../docs/Faheem_DSD_Complete_Pack_v0_1/diagrams/12_outbox_recovery.svg>) · same bytes as [Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/12_outbox_recovery.svg](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/12_outbox_recovery.svg>)
- [diagrams/13_seq_drive.png](<../docs/Faheem_DSD_Complete_Pack_v0_1/diagrams/13_seq_drive.png>) · same bytes as [Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/13_seq_drive.png](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/13_seq_drive.png>)
- [diagrams/14_seq_publication.png](<../docs/Faheem_DSD_Complete_Pack_v0_1/diagrams/14_seq_publication.png>) · same bytes as [Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/14_seq_publication.png](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Diagrams/14_seq_publication.png>)
- [editable_md/00_DSD_Reader_Guide.md](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/00_DSD_Reader_Guide.md>) · same bytes as [Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Markdown/00_DSD_Reader_Guide.md](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Markdown/00_DSD_Reader_Guide.md>)
- [editable_md/01_DSD_Core_Architecture.md](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/01_DSD_Core_Architecture.md>) · same bytes as [Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Markdown/01_DSD_Core_Architecture.md](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Markdown/01_DSD_Core_Architecture.md>)
- [editable_md/02_DSD_Google_Drive_Synchronization.md](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/02_DSD_Google_Drive_Synchronization.md>) · same bytes as [Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Markdown/02_DSD_Google_Drive_Synchronization.md](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Markdown/02_DSD_Google_Drive_Synchronization.md>)
- [editable_md/03_DSD_Ingestion_Identity_PDF.md](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/03_DSD_Ingestion_Identity_PDF.md>) · same bytes as [Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Markdown/03_DSD_Ingestion_Identity_PDF.md](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Markdown/03_DSD_Ingestion_Identity_PDF.md>)
- [editable_md/04_DSD_Academic_Rules_Publication.md](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/04_DSD_Academic_Rules_Publication.md>) · same bytes as [Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Markdown/04_DSD_Academic_Rules_Publication.md](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Markdown/04_DSD_Academic_Rules_Publication.md>)
- [editable_md/05_DSD_Interfaces_AI_Operations.md](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/05_DSD_Interfaces_AI_Operations.md>) · same bytes as [Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Markdown/05_DSD_Interfaces_AI_Operations.md](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Markdown/05_DSD_Interfaces_AI_Operations.md>)
- [editable_md/06_DSD_Contracts_Tests_Sprints.md](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/06_DSD_Contracts_Tests_Sprints.md>) · same bytes as [Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Markdown/06_DSD_Contracts_Tests_Sprints.md](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Markdown/06_DSD_Contracts_Tests_Sprints.md>)
- [editable_md/07_DSD_Traceability_Matrix.md](<../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/07_DSD_Traceability_Matrix.md>) · same bytes as [Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Markdown/07_DSD_Traceability_Matrix.md](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/03_Editable_DSD_Sources/Markdown/07_DSD_Traceability_Matrix.md>)
- [Faheem_Detailed_Software_Design_Complete_AR.pdf](<../docs/Faheem_DSD_Complete_Pack_v0_1/Faheem_Detailed_Software_Design_Complete_AR.pdf>) · 96 pages
- [pdf/00_DSD_Reader_Guide.pdf](<../docs/Faheem_DSD_Complete_Pack_v0_1/pdf/00_DSD_Reader_Guide.pdf>) · same bytes as [Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/02_Detailed_Software_Design/Individual_PDFs/00_DSD_Reader_Guide.pdf](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/02_Detailed_Software_Design/Individual_PDFs/00_DSD_Reader_Guide.pdf>)
- [pdf/01_DSD_Core_Architecture.pdf](<../docs/Faheem_DSD_Complete_Pack_v0_1/pdf/01_DSD_Core_Architecture.pdf>) · same bytes as [Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/02_Detailed_Software_Design/Individual_PDFs/01_DSD_Core_Architecture.pdf](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/02_Detailed_Software_Design/Individual_PDFs/01_DSD_Core_Architecture.pdf>)
- [pdf/02_DSD_Google_Drive_Synchronization.pdf](<../docs/Faheem_DSD_Complete_Pack_v0_1/pdf/02_DSD_Google_Drive_Synchronization.pdf>) · same bytes as [Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/02_Detailed_Software_Design/Individual_PDFs/02_DSD_Google_Drive_Synchronization.pdf](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/02_Detailed_Software_Design/Individual_PDFs/02_DSD_Google_Drive_Synchronization.pdf>)
- [pdf/03_DSD_Ingestion_Identity_PDF.pdf](<../docs/Faheem_DSD_Complete_Pack_v0_1/pdf/03_DSD_Ingestion_Identity_PDF.pdf>) · same bytes as [Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/02_Detailed_Software_Design/Individual_PDFs/03_DSD_Ingestion_Identity_PDF.pdf](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/02_Detailed_Software_Design/Individual_PDFs/03_DSD_Ingestion_Identity_PDF.pdf>)
- [pdf/04_DSD_Academic_Rules_Publication.pdf](<../docs/Faheem_DSD_Complete_Pack_v0_1/pdf/04_DSD_Academic_Rules_Publication.pdf>) · same bytes as [Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/02_Detailed_Software_Design/Individual_PDFs/04_DSD_Academic_Rules_Publication.pdf](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/02_Detailed_Software_Design/Individual_PDFs/04_DSD_Academic_Rules_Publication.pdf>)
- [pdf/05_DSD_Interfaces_AI_Operations.pdf](<../docs/Faheem_DSD_Complete_Pack_v0_1/pdf/05_DSD_Interfaces_AI_Operations.pdf>) · same bytes as [Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/02_Detailed_Software_Design/Individual_PDFs/05_DSD_Interfaces_AI_Operations.pdf](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/02_Detailed_Software_Design/Individual_PDFs/05_DSD_Interfaces_AI_Operations.pdf>)
- [pdf/06_DSD_Contracts_Tests_Sprints.pdf](<../docs/Faheem_DSD_Complete_Pack_v0_1/pdf/06_DSD_Contracts_Tests_Sprints.pdf>) · same bytes as [Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/02_Detailed_Software_Design/Individual_PDFs/06_DSD_Contracts_Tests_Sprints.pdf](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/02_Detailed_Software_Design/Individual_PDFs/06_DSD_Contracts_Tests_Sprints.pdf>)
- [pdf/07_DSD_Traceability_Matrix.pdf](<../docs/Faheem_DSD_Complete_Pack_v0_1/pdf/07_DSD_Traceability_Matrix.pdf>) · same bytes as [Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/02_Detailed_Software_Design/Individual_PDFs/07_DSD_Traceability_Matrix.pdf](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/02_Detailed_Software_Design/Individual_PDFs/07_DSD_Traceability_Matrix.pdf>)

### Faheem_Implementation_Baseline_v0.1

- [Faheem_Implementation_Baseline_v0.1/01_Decisions_and_Traceability/Faheem_Consolidated_Decisions_and_Gap_Analysis_v0.1.docx](<../docs/Faheem_Implementation_Baseline_v0.1/Faheem_Implementation_Baseline_v0.1/01_Decisions_and_Traceability/Faheem_Consolidated_Decisions_and_Gap_Analysis_v0.1.docx>)
- [Faheem_Implementation_Baseline_v0.1/01_Decisions_and_Traceability/Faheem_Consolidated_Decisions_and_Gap_Analysis_v0.1.md](<../docs/Faheem_Implementation_Baseline_v0.1/Faheem_Implementation_Baseline_v0.1/01_Decisions_and_Traceability/Faheem_Consolidated_Decisions_and_Gap_Analysis_v0.1.md>)
- [Faheem_Implementation_Baseline_v0.1/01_Decisions_and_Traceability/Faheem_Consolidated_Decisions_and_Gap_Analysis_v0.1.pdf](<../docs/Faheem_Implementation_Baseline_v0.1/Faheem_Implementation_Baseline_v0.1/01_Decisions_and_Traceability/Faheem_Consolidated_Decisions_and_Gap_Analysis_v0.1.pdf>) · 14 pages
- [Faheem_Implementation_Baseline_v0.1/01_Decisions_and_Traceability/Faheem_Decisions_and_Gap_Register_v0.1.json](<../docs/Faheem_Implementation_Baseline_v0.1/Faheem_Implementation_Baseline_v0.1/01_Decisions_and_Traceability/Faheem_Decisions_and_Gap_Register_v0.1.json>)
- [Faheem_Implementation_Baseline_v0.1/01_Decisions_and_Traceability/Faheem_DSD_MARK_Delegated_Decisions_Q163-Q220.md](<../docs/Faheem_Implementation_Baseline_v0.1/Faheem_Implementation_Baseline_v0.1/01_Decisions_and_Traceability/Faheem_DSD_MARK_Delegated_Decisions_Q163-Q220.md>)
- [Faheem_Implementation_Baseline_v0.1/README_AR.md](<../docs/Faheem_Implementation_Baseline_v0.1/Faheem_Implementation_Baseline_v0.1/README_AR.md>)
- [Faheem_Implementation_Baseline_v0.1/SHA256SUMS.txt](<../docs/Faheem_Implementation_Baseline_v0.1/Faheem_Implementation_Baseline_v0.1/SHA256SUMS.txt>)

### Faheem_Implementation_Baseline_v1.0_Full

- [Faheem_Implementation_Baseline_v1.0/00_Diagrams/01_architecture.dot](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/00_Diagrams/01_architecture.dot>)
- [Faheem_Implementation_Baseline_v1.0/00_Diagrams/01_architecture.png](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/00_Diagrams/01_architecture.png>)
- [Faheem_Implementation_Baseline_v1.0/00_Diagrams/02_data.dot](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/00_Diagrams/02_data.dot>)
- [Faheem_Implementation_Baseline_v1.0/00_Diagrams/02_data.png](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/00_Diagrams/02_data.png>)
- [Faheem_Implementation_Baseline_v1.0/00_Diagrams/03_publication.dot](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/00_Diagrams/03_publication.dot>)
- [Faheem_Implementation_Baseline_v1.0/00_Diagrams/03_publication.png](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/00_Diagrams/03_publication.png>)
- [Faheem_Implementation_Baseline_v1.0/00_Diagrams/04_identity.dot](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/00_Diagrams/04_identity.dot>)
- [Faheem_Implementation_Baseline_v1.0/00_Diagrams/04_identity.png](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/00_Diagrams/04_identity.png>)
- [Faheem_Implementation_Baseline_v1.0/00_Diagrams/05_recovery.dot](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/00_Diagrams/05_recovery.dot>)
- [Faheem_Implementation_Baseline_v1.0/00_Diagrams/05_recovery.png](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/00_Diagrams/05_recovery.png>)
- [Faheem_Implementation_Baseline_v1.0/00_Diagrams/06_testing.dot](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/00_Diagrams/06_testing.dot>)
- [Faheem_Implementation_Baseline_v1.0/00_Diagrams/06_testing.png](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/00_Diagrams/06_testing.png>)
- [Faheem_Implementation_Baseline_v1.0/00_Diagrams/07_security.dot](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/00_Diagrams/07_security.dot>)
- [Faheem_Implementation_Baseline_v1.0/00_Diagrams/07_security.png](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/00_Diagrams/07_security.png>)
- [Faheem_Implementation_Baseline_v1.0/00_Diagrams/08_deployment.dot](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/00_Diagrams/08_deployment.dot>)
- [Faheem_Implementation_Baseline_v1.0/00_Diagrams/08_deployment.png](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/00_Diagrams/08_deployment.png>)
- [Faheem_Implementation_Baseline_v1.0/01_Decisions_and_Traceability/Faheem_Consolidated_Decisions_and_Gap_Analysis_v0.1.docx](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/01_Decisions_and_Traceability/Faheem_Consolidated_Decisions_and_Gap_Analysis_v0.1.docx>) · same bytes as [Faheem_Implementation_Baseline_v0.1/Faheem_Implementation_Baseline_v0.1/01_Decisions_and_Traceability/Faheem_Consolidated_Decisions_and_Gap_Analysis_v0.1.docx](<../docs/Faheem_Implementation_Baseline_v0.1/Faheem_Implementation_Baseline_v0.1/01_Decisions_and_Traceability/Faheem_Consolidated_Decisions_and_Gap_Analysis_v0.1.docx>)
- [Faheem_Implementation_Baseline_v1.0/01_Decisions_and_Traceability/Faheem_Consolidated_Decisions_and_Gap_Analysis_v0.1.md](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/01_Decisions_and_Traceability/Faheem_Consolidated_Decisions_and_Gap_Analysis_v0.1.md>) · same bytes as [Faheem_Implementation_Baseline_v0.1/Faheem_Implementation_Baseline_v0.1/01_Decisions_and_Traceability/Faheem_Consolidated_Decisions_and_Gap_Analysis_v0.1.md](<../docs/Faheem_Implementation_Baseline_v0.1/Faheem_Implementation_Baseline_v0.1/01_Decisions_and_Traceability/Faheem_Consolidated_Decisions_and_Gap_Analysis_v0.1.md>)
- [Faheem_Implementation_Baseline_v1.0/01_Decisions_and_Traceability/Faheem_Consolidated_Decisions_and_Gap_Analysis_v0.1.pdf](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/01_Decisions_and_Traceability/Faheem_Consolidated_Decisions_and_Gap_Analysis_v0.1.pdf>) · same bytes as [Faheem_Implementation_Baseline_v0.1/Faheem_Implementation_Baseline_v0.1/01_Decisions_and_Traceability/Faheem_Consolidated_Decisions_and_Gap_Analysis_v0.1.pdf](<../docs/Faheem_Implementation_Baseline_v0.1/Faheem_Implementation_Baseline_v0.1/01_Decisions_and_Traceability/Faheem_Consolidated_Decisions_and_Gap_Analysis_v0.1.pdf>)
- [Faheem_Implementation_Baseline_v1.0/01_Decisions_and_Traceability/Faheem_Decisions_and_Gap_Register_v0.1.json](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/01_Decisions_and_Traceability/Faheem_Decisions_and_Gap_Register_v0.1.json>) · same bytes as [Faheem_Implementation_Baseline_v0.1/Faheem_Implementation_Baseline_v0.1/01_Decisions_and_Traceability/Faheem_Decisions_and_Gap_Register_v0.1.json](<../docs/Faheem_Implementation_Baseline_v0.1/Faheem_Implementation_Baseline_v0.1/01_Decisions_and_Traceability/Faheem_Decisions_and_Gap_Register_v0.1.json>)
- [Faheem_Implementation_Baseline_v1.0/01_Decisions_and_Traceability/Faheem_DSD_MARK_Delegated_Decisions_Q163-Q220.md](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/01_Decisions_and_Traceability/Faheem_DSD_MARK_Delegated_Decisions_Q163-Q220.md>) · same bytes as [Faheem_Implementation_Baseline_v0.1/Faheem_Implementation_Baseline_v0.1/01_Decisions_and_Traceability/Faheem_DSD_MARK_Delegated_Decisions_Q163-Q220.md](<../docs/Faheem_Implementation_Baseline_v0.1/Faheem_Implementation_Baseline_v0.1/01_Decisions_and_Traceability/Faheem_DSD_MARK_Delegated_Decisions_Q163-Q220.md>)
- [Faheem_Implementation_Baseline_v1.0/01_Decisions_and_Traceability/Requirement_Decision_Test_Matrix.csv](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/01_Decisions_and_Traceability/Requirement_Decision_Test_Matrix.csv>)
- [Faheem_Implementation_Baseline_v1.0/02_Database_Design/02_ERD_Data_Dictionary.docx](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/02_Database_Design/02_ERD_Data_Dictionary.docx>)
- [Faheem_Implementation_Baseline_v1.0/02_Database_Design/02_ERD_Data_Dictionary.md](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/02_Database_Design/02_ERD_Data_Dictionary.md>)
- [Faheem_Implementation_Baseline_v1.0/02_Database_Design/02_ERD_Data_Dictionary.pdf](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/02_Database_Design/02_ERD_Data_Dictionary.pdf>) · 4 pages
- [Faheem_Implementation_Baseline_v1.0/02_Database_Design/03_PostgreSQL_Transactions_and_Migrations.docx](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/02_Database_Design/03_PostgreSQL_Transactions_and_Migrations.docx>)
- [Faheem_Implementation_Baseline_v1.0/02_Database_Design/03_PostgreSQL_Transactions_and_Migrations.md](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/02_Database_Design/03_PostgreSQL_Transactions_and_Migrations.md>)
- [Faheem_Implementation_Baseline_v1.0/02_Database_Design/03_PostgreSQL_Transactions_and_Migrations.pdf](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/02_Database_Design/03_PostgreSQL_Transactions_and_Migrations.pdf>) · 3 pages
- [Faheem_Implementation_Baseline_v1.0/02_Database_Design/schema_candidate.sql](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/02_Database_Design/schema_candidate.sql>)
- [Faheem_Implementation_Baseline_v1.0/03_API_and_Events/04_Service_API_and_Event_Contracts.docx](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/03_API_and_Events/04_Service_API_and_Event_Contracts.docx>)
- [Faheem_Implementation_Baseline_v1.0/03_API_and_Events/04_Service_API_and_Event_Contracts.md](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/03_API_and_Events/04_Service_API_and_Event_Contracts.md>)
- [Faheem_Implementation_Baseline_v1.0/03_API_and_Events/04_Service_API_and_Event_Contracts.pdf](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/03_API_and_Events/04_Service_API_and_Event_Contracts.pdf>) · 3 pages
- [Faheem_Implementation_Baseline_v1.0/03_API_and_Events/05_Event_Catalog_and_State_Machines.docx](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/03_API_and_Events/05_Event_Catalog_and_State_Machines.docx>)
- [Faheem_Implementation_Baseline_v1.0/03_API_and_Events/05_Event_Catalog_and_State_Machines.md](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/03_API_and_Events/05_Event_Catalog_and_State_Machines.md>)
- [Faheem_Implementation_Baseline_v1.0/03_API_and_Events/05_Event_Catalog_and_State_Machines.pdf](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/03_API_and_Events/05_Event_Catalog_and_State_Machines.pdf>) · 3 pages
- [Faheem_Implementation_Baseline_v1.0/03_API_and_Events/openapi_candidate.yaml](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/03_API_and_Events/openapi_candidate.yaml>)
- [Faheem_Implementation_Baseline_v1.0/04_Workflows_and_Algorithms/06_Algorithm_Specifications.docx](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/04_Workflows_and_Algorithms/06_Algorithm_Specifications.docx>)
- [Faheem_Implementation_Baseline_v1.0/04_Workflows_and_Algorithms/06_Algorithm_Specifications.md](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/04_Workflows_and_Algorithms/06_Algorithm_Specifications.md>)
- [Faheem_Implementation_Baseline_v1.0/04_Workflows_and_Algorithms/06_Algorithm_Specifications.pdf](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/04_Workflows_and_Algorithms/06_Algorithm_Specifications.pdf>) · 3 pages
- [Faheem_Implementation_Baseline_v1.0/04_Workflows_and_Algorithms/07_Sequence_Diagrams_and_Recovery.docx](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/04_Workflows_and_Algorithms/07_Sequence_Diagrams_and_Recovery.docx>)
- [Faheem_Implementation_Baseline_v1.0/04_Workflows_and_Algorithms/07_Sequence_Diagrams_and_Recovery.md](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/04_Workflows_and_Algorithms/07_Sequence_Diagrams_and_Recovery.md>)
- [Faheem_Implementation_Baseline_v1.0/04_Workflows_and_Algorithms/07_Sequence_Diagrams_and_Recovery.pdf](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/04_Workflows_and_Algorithms/07_Sequence_Diagrams_and_Recovery.pdf>) · 3 pages
- [Faheem_Implementation_Baseline_v1.0/05_Security_and_Authorization/08_Security_and_RBAC.docx](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/05_Security_and_Authorization/08_Security_and_RBAC.docx>)
- [Faheem_Implementation_Baseline_v1.0/05_Security_and_Authorization/08_Security_and_RBAC.md](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/05_Security_and_Authorization/08_Security_and_RBAC.md>)
- [Faheem_Implementation_Baseline_v1.0/05_Security_and_Authorization/08_Security_and_RBAC.pdf](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/05_Security_and_Authorization/08_Security_and_RBAC.pdf>) · 3 pages
- [Faheem_Implementation_Baseline_v1.0/06_Implementation_Plan/09_Implementation_Roadmap_and_Backlog.docx](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/06_Implementation_Plan/09_Implementation_Roadmap_and_Backlog.docx>)
- [Faheem_Implementation_Baseline_v1.0/06_Implementation_Plan/09_Implementation_Roadmap_and_Backlog.md](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/06_Implementation_Plan/09_Implementation_Roadmap_and_Backlog.md>)
- [Faheem_Implementation_Baseline_v1.0/06_Implementation_Plan/09_Implementation_Roadmap_and_Backlog.pdf](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/06_Implementation_Plan/09_Implementation_Roadmap_and_Backlog.pdf>) · 3 pages
- [Faheem_Implementation_Baseline_v1.0/07_Testing_and_Fixtures/10_Test_Strategy_and_Acceptance.docx](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/07_Testing_and_Fixtures/10_Test_Strategy_and_Acceptance.docx>)
- [Faheem_Implementation_Baseline_v1.0/07_Testing_and_Fixtures/10_Test_Strategy_and_Acceptance.md](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/07_Testing_and_Fixtures/10_Test_Strategy_and_Acceptance.md>)
- [Faheem_Implementation_Baseline_v1.0/07_Testing_and_Fixtures/10_Test_Strategy_and_Acceptance.pdf](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/07_Testing_and_Fixtures/10_Test_Strategy_and_Acceptance.pdf>) · 3 pages
- [Faheem_Implementation_Baseline_v1.0/07_Testing_and_Fixtures/11_Test_Data_and_Expected_Results.docx](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/07_Testing_and_Fixtures/11_Test_Data_and_Expected_Results.docx>)
- [Faheem_Implementation_Baseline_v1.0/07_Testing_and_Fixtures/11_Test_Data_and_Expected_Results.md](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/07_Testing_and_Fixtures/11_Test_Data_and_Expected_Results.md>)
- [Faheem_Implementation_Baseline_v1.0/07_Testing_and_Fixtures/11_Test_Data_and_Expected_Results.pdf](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/07_Testing_and_Fixtures/11_Test_Data_and_Expected_Results.pdf>) · 2 pages
- [Faheem_Implementation_Baseline_v1.0/07_Testing_and_Fixtures/fixtures/expected_results.json](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/07_Testing_and_Fixtures/fixtures/expected_results.json>)
- [Faheem_Implementation_Baseline_v1.0/07_Testing_and_Fixtures/fixtures/marks_rows.csv](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/07_Testing_and_Fixtures/fixtures/marks_rows.csv>)
- [Faheem_Implementation_Baseline_v1.0/07_Testing_and_Fixtures/tests/test_grade_policy.py](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/07_Testing_and_Fixtures/tests/test_grade_policy.py>)
- [Faheem_Implementation_Baseline_v1.0/08_Operations_and_Deployment/12_Deployment_and_Operations_Runbook.docx](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/08_Operations_and_Deployment/12_Deployment_and_Operations_Runbook.docx>)
- [Faheem_Implementation_Baseline_v1.0/08_Operations_and_Deployment/12_Deployment_and_Operations_Runbook.md](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/08_Operations_and_Deployment/12_Deployment_and_Operations_Runbook.md>)
- [Faheem_Implementation_Baseline_v1.0/08_Operations_and_Deployment/12_Deployment_and_Operations_Runbook.pdf](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/08_Operations_and_Deployment/12_Deployment_and_Operations_Runbook.pdf>) · 3 pages
- [Faheem_Implementation_Baseline_v1.0/08_Operations_and_Deployment/13_Observability_and_Incident_Response.docx](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/08_Operations_and_Deployment/13_Observability_and_Incident_Response.docx>)
- [Faheem_Implementation_Baseline_v1.0/08_Operations_and_Deployment/13_Observability_and_Incident_Response.md](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/08_Operations_and_Deployment/13_Observability_and_Incident_Response.md>)
- [Faheem_Implementation_Baseline_v1.0/08_Operations_and_Deployment/13_Observability_and_Incident_Response.pdf](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/08_Operations_and_Deployment/13_Observability_and_Incident_Response.pdf>) · 2 pages
- [Faheem_Implementation_Baseline_v1.0/09_Pilot_and_Acceptance/14_Pilot_Validation_and_Release_Gate.docx](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/09_Pilot_and_Acceptance/14_Pilot_Validation_and_Release_Gate.docx>)
- [Faheem_Implementation_Baseline_v1.0/09_Pilot_and_Acceptance/14_Pilot_Validation_and_Release_Gate.md](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/09_Pilot_and_Acceptance/14_Pilot_Validation_and_Release_Gate.md>)
- [Faheem_Implementation_Baseline_v1.0/09_Pilot_and_Acceptance/14_Pilot_Validation_and_Release_Gate.pdf](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/09_Pilot_and_Acceptance/14_Pilot_Validation_and_Release_Gate.pdf>) · 3 pages
- [Faheem_Implementation_Baseline_v1.0/Faheem_Implementation_Baseline_v1.0_Combined.pdf](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/Faheem_Implementation_Baseline_v1.0_Combined.pdf>) · 52 pages
- [Faheem_Implementation_Baseline_v1.0/README_AR.md](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/README_AR.md>)
- [Faheem_Implementation_Baseline_v1.0/SHA256SUMS.txt](<../docs/Faheem_Implementation_Baseline_v1.0_Full/Faheem_Implementation_Baseline_v1.0/SHA256SUMS.txt>)

### Faheem_MVP_All_PDFs_v2

- [00_Faheem_Document_Guide.pdf](<../docs/Faheem_MVP_All_PDFs_v2/00_Faheem_Document_Guide.pdf>) · 5 pages
- [01_Faheem_SRS_Requirements.pdf](<../docs/Faheem_MVP_All_PDFs_v2/01_Faheem_SRS_Requirements.pdf>) · 57 pages
- [02_Faheem_Business_Rules.pdf](<../docs/Faheem_MVP_All_PDFs_v2/02_Faheem_Business_Rules.pdf>) · 11 pages
- [03_Faheem_Architecture_and_TDR.pdf](<../docs/Faheem_MVP_All_PDFs_v2/03_Faheem_Architecture_and_TDR.pdf>) · 18 pages
- [04_Faheem_Data_Model_ERD.pdf](<../docs/Faheem_MVP_All_PDFs_v2/04_Faheem_Data_Model_ERD.pdf>) · 37 pages
- [05_Faheem_Security_Quality_Release.pdf](<../docs/Faheem_MVP_All_PDFs_v2/05_Faheem_Security_Quality_Release.pdf>) · 9 pages
- [06_Faheem_Sprint_Backlog.pdf](<../docs/Faheem_MVP_All_PDFs_v2/06_Faheem_Sprint_Backlog.pdf>) · 39 pages
- [07_Faheem_Decisions_and_Open_Issues.pdf](<../docs/Faheem_MVP_All_PDFs_v2/07_Faheem_Decisions_and_Open_Issues.pdf>) · same bytes as [Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/01_Requirements_Architecture_and_Planning/Individual_PDFs/07_Faheem_Decisions_and_Open_Issues.pdf](<../docs/Faheem_Documentation_Package_1.0v/Faheem_Documentation_Package_1.0v/01_Requirements_Architecture_and_Planning/Individual_PDFs/07_Faheem_Decisions_and_Open_Issues.pdf>)
- [Faheem_MVP_Full_Specification_v2_Arabic_RTL.pdf](<../docs/Faheem_MVP_All_PDFs_v2/Faheem_MVP_Full_Specification_v2_Arabic_RTL.pdf>) · 188 pages
- [manifest.json](<../docs/Faheem_MVP_All_PDFs_v2/manifest.json>)

### Faheem_MVP_Documentation_PDFs

- [00_Faheem_Document_Guide.pdf](<../docs/Faheem_MVP_Documentation_PDFs/00_Faheem_Document_Guide.pdf>) · same bytes as [Faheem_Download_All_Documents/00_Faheem_Document_Guide.pdf](<../docs/Faheem_Download_All_Documents/00_Faheem_Document_Guide.pdf>)
- [01_Faheem_SRS_Requirements.pdf](<../docs/Faheem_MVP_Documentation_PDFs/01_Faheem_SRS_Requirements.pdf>) · same bytes as [Faheem_Download_All_Documents/01_Faheem_SRS_Requirements.pdf](<../docs/Faheem_Download_All_Documents/01_Faheem_SRS_Requirements.pdf>)
- [02_Faheem_Business_Rules.pdf](<../docs/Faheem_MVP_Documentation_PDFs/02_Faheem_Business_Rules.pdf>) · same bytes as [Faheem_Download_All_Documents/02_Faheem_Business_Rules.pdf](<../docs/Faheem_Download_All_Documents/02_Faheem_Business_Rules.pdf>)
- [03_Faheem_Architecture_and_TDR.pdf](<../docs/Faheem_MVP_Documentation_PDFs/03_Faheem_Architecture_and_TDR.pdf>) · same bytes as [Faheem_Download_All_Documents/03_Faheem_Architecture_and_TDR.pdf](<../docs/Faheem_Download_All_Documents/03_Faheem_Architecture_and_TDR.pdf>)
- [04_Faheem_Data_Model_ERD.pdf](<../docs/Faheem_MVP_Documentation_PDFs/04_Faheem_Data_Model_ERD.pdf>) · same bytes as [Faheem_Download_All_Documents/04_Faheem_Data_Model_ERD.pdf](<../docs/Faheem_Download_All_Documents/04_Faheem_Data_Model_ERD.pdf>)
- [05_Faheem_Security_Quality_Release.pdf](<../docs/Faheem_MVP_Documentation_PDFs/05_Faheem_Security_Quality_Release.pdf>) · same bytes as [Faheem_Download_All_Documents/05_Faheem_Security_Quality_Release.pdf](<../docs/Faheem_Download_All_Documents/05_Faheem_Security_Quality_Release.pdf>)
- [06_Faheem_Sprint_Backlog.pdf](<../docs/Faheem_MVP_Documentation_PDFs/06_Faheem_Sprint_Backlog.pdf>) · same bytes as [Faheem_Download_All_Documents/06_Faheem_Sprint_Backlog.pdf](<../docs/Faheem_Download_All_Documents/06_Faheem_Sprint_Backlog.pdf>)
- [07_Faheem_Decisions_and_Open_Issues.pdf](<../docs/Faheem_MVP_Documentation_PDFs/07_Faheem_Decisions_and_Open_Issues.pdf>) · same bytes as [Faheem_Download_All_Documents/07_Faheem_Decisions_and_Open_Issues.pdf](<../docs/Faheem_Download_All_Documents/07_Faheem_Decisions_and_Open_Issues.pdf>)
- [Faheem_MVP_Complete_Documentation.pdf](<../docs/Faheem_MVP_Documentation_PDFs/Faheem_MVP_Complete_Documentation.pdf>) · same bytes as [Faheem_Download_All_Documents/Faheem_Complete_Arabic_RTL.pdf](<../docs/Faheem_Download_All_Documents/Faheem_Complete_Arabic_RTL.pdf>)
- [manifest.json](<../docs/Faheem_MVP_Documentation_PDFs/manifest.json>)

