# S07 · Student Web, Telegram, search, honours and reports

**Goal** — Give students accessible Arabic journeys and consistent authorized academic information across channels.  
**Delivery leads** — Web, API and Telegram engineering with accessibility, privacy and Faculty review.  
**Entry** — S02 sessions and scope, S05 published results/read freshness, S06 projection contract. Use approved synthetic disclosure while U05, U13 and U14 are pending.

## Sprint backlog

### F20 · Shared student journeys

- [ ] Put authorization, publication freshness, localization, validation and retry states in shared application services. Deliver login, claims, search, marks, academic status/averages and reports here. Hand shared Web/API and private Telegram components to S09–S11 for library, submissions/own status and Zanqa parity. Use a central `Asia/Damascus` presentation timezone and document the `ar-SY` date and number conventions used for Arabic output. Maintain responsive RTL layout, keyboard/focus behavior, readable errors, loading/empty/pending states, bounded pages and accessible progress.
- [ ] Confirm compatibility and role restrictions for channel links, buttons, deep links, protected API and report delivery. Maintain privacy for unlinked accounts and when external services are unavailable.

**Accept** — Arabic journeys, dates, number display and errors agree across channels and in reports. Verify reflow, accessible names, keyboard and Arabic assistive-technology acceptance at the agreed mobile, tablet and desktop sizes. S13 verifies parity for journeys delivered by S09–S11.

### F21 · Governed search and academic profile

- [ ] Implement normalized Arabic name search, authorized university identifier lookup, year-scoped exam-number search and Academic Year/course filters, canonical deduplication and privacy-approved result cards. Make disclosure field-specific to viewer, including outside account ownership. Keep private result detail, account fields and official identity evidence access separately scoped.
- [ ] Render course offerings, original Study Year and attempt history across Academic Years, selected mark/session, actual pass period, attempt counts, carried/unattempted items, status and assistance eligibility. Display highest and lowest marks with course names for each Study Year. Include annual and cumulative averages with original-year and assistance explanations, course-mark lookup and a progress chart for averages and pass/carry counts. Use one consistent published read snapshot and explicit stale/pending/unavailable states.

**Accept** — Mixed filters and multi-year data return the same authorized record across Web/API/Telegram, with no leak on unauthorized lookup. Test pagination, canonical Arabic names, scoped number reuse and recoverable staleness.

### F22 · Honour boards

- [ ] Deliver study-year, years 4–5 department, combined all-study-year/overall and course/session rankings with verified cohort, eligibility, null/undefined exclusion, tie policy, freshness and approved disclosure fields. Persist the applicable policy version in every derived ranking snapshot and invalidate rankings on relevant policy changes. Prevent stale, unofficial, replaced or unverified records from becoming rank entries. Apply correct labels, limits and deterministic ordering to all views.

**Accept** — Verify tie boundaries, years 4–5 departments, course-session isolation, hidden/disclosed data, and refresh after a correction. Withhold official boards until the Faculty approves eligibility and disclosure.

### F23 · Mark notices and transcripts

- [ ] Produce a single-result notice and multi-page Arabic transcript with accessible chart summaries and current publication context. Use private generation, authenticated downloads and Telegram delivery status. Protect temporary output, restrict retention, recheck authorization/version on retrieval, and invalidate stale report files when marks or permissions change.
- [ ] Verify approved report text/templates, ligatures and RTL direction, numbers, dates and Arabic charts. Confirm print layout, page breaks, and searchable/copyable text without revealing outdated marks or private account details.

**Accept** — Verify a consistent report during a concurrent correction, rejection for a different account, cleanup after correction, and aligned export and Telegram delivery. Run visual and text-extraction tests on agreed Arabic fixtures.

## Exit and handoff

Demo both student channels through an authorized record, filtered search, official and updating data, ranking and PDF. Capture A11y and role evidence for S13. Use `apps/mvp/http.py`, Web/API URL config, templates, `reports.py`, `telegram.py` and the acceptance browser and RTL fixtures.
