# S09 · Faculty teaching materials and student library

**Goal** — Automatically publish eligible Faculty material and let students find, preview and download verified revisions.  
**Delivery leads** — Educational Content and Drive integration, with Faculty catalogue and accessibility review.  
**Entry** — S01 course/course-year references, S03 verified copy and archive lifecycle, S04 teaching route and S07 shared presentation boundary. Live hierarchy and archive policy depend on U07/U16.

## Sprint backlog

### F24 · Official teaching publication and archives

- [ ] Classify approved Faculty lecture, slides and teaching PDFs by canonical Course, global original Study Year, Academic Year, type and authorized source. Verify the PDF and managed copy, then let Educational Content automatically publish valid material with provider/revision provenance.
- [ ] Run scheduled and authorized manual refreshes for teaching sources using the scoped operator interface. Confirm that an approved additional external source, if any is configured, meets the same verification, copy and provenance contract as Faculty Drive teaching material.
- [ ] Retain allowed Faculty revisions across Academic Years, expose current/archived state, and reconcile renamed, moved, obsolete, unavailable and withdrawn sources. Preserve live versions through failed repair. Audit owner-level publication and withdrawal and remove revoked visibility from linked guides and caches.

**Accept** — Faculty updates change the current copy and retain allowed archive versions. Unauthorized roots, invalid material and shared-offline or corrupted copies remain inaccessible. Demonstrate repair and automatic publishing after domain verification.

### F25 · Library browsing, search, preview and download

- [ ] Deliver Academic Year, Study Year, Course and material navigation with branch counts, archive filtering, bounded search/pagination and metadata parity on Web/API/Telegram. Apply the approved access model to browse, preview and download independently.
- [ ] Fetch/serve only intact authorized Platform bytes. Support safe retry and status on provider outage, enqueue a bounded verification/repair action and keep catalogue, results and other features usable. Check current availability and permissions at download so stale links cannot bypass withdrawal.

**Accept** — Browse and filter multiple years, courses and archived revisions through both channels. Test pagination, inaccessible and withdrawn links, digest mismatch, interrupted fetch, recovery and valid authorized preview/download. Capture approved live Drive archival and ACL evidence.

## Exit and handoff

Demo a new lecture, a revision, an archive search and a verified download during and after a managed-copy outage. Hand revision/source eligibility data to S10 and S11. Use `apps/mvp/content.py`, `drive.py`, `storage.py`, student templates/API and content tests.
