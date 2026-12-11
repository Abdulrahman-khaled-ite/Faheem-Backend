# S04 · Official PDF ingestion and annual identity

**Goal** — Produce verifiable row-level evidence for one official scope from an authorized digital PDF.  
**Delivery leads** — Ingestion and academic identity engineering, with Faculty source review.  
**Entry** — S01 reference scopes, S03 source and snapshot contract. Build alongside provider qualification using synthetic digital fixtures. U09 and U10 govern authorizing new layouts and identity evidence.

## Sprint backlog

### F10 · Source gate and authoritative document context

- [ ] Select an explicit versioned parser profile for the approved root, course, year and session. Verify actual type, allowed length, digest, text-layer availability and per-page context independently of naming or file placement. Prove course resolution against aliases and the stable original Study Year, without requiring a course code embedded in the PDF.
- [ ] Extract the designated official final column, optional reliable components, full name and annual exam-number evidence with page/table/row references. Preserve display name and a separate normalized Arabic form. Cover multiple pages, RTL shaping, Arabic-Indic digits, repeated headers, duplicate/conflicting rows, blanks, out-of-range values and valid zero. Use null and reasons for absence or unreadable values. Route Faculty teaching to Content and keep submissions out of the marks pipeline.
- [ ] Reject context ambiguity, failed scope binding and unsupported image-only/multi-scope files. Produce a complete document-level summary of page coverage, context checks, row counts and failure reasons before handoff. Account for each malformed or untrusted row in restricted evidence and show sanitized document/operation references, timestamps and codes to operators. Permit image-only or multi-scope workflows only when an approved design and fixtures exist.

**Accept** — Verify the official corpus and synthetic positive and negative layouts, including valid rows mixed with tolerated failures, all-page context mismatch, wrong profile binding, exact duplicate versus conflicting rows and forged/wrong-class PDFs. Apply input size/page/time/resource bounds inside the isolated runtime.

### F11 · Core-owned job and evidence handoff

- [ ] Review versioned request, acceptance/status, progress, completion and result-reference contracts. Core owns the job, attempt and lifecycle. Carry job/attempt/source/revision/snapshot/profile/correlation identifiers, sequence, digest and version checks. Use bounded private result access and verify checksum, supported versions and scope before ingesting. Fence stale leases, repeated attempts and out-of-order state changes.
- [ ] Persist structured transient, document-blocking, tolerated-row and unknown-outcome errors without sensitive bytes or values in logs. Persist minimum sufficient row evidence and dispositions through artifact TTL, and preserve evidence needed to explain each current grade. Support controlled pause and resume, transient retry, stage-safe checkpoints and audited re-extraction request. Qualify backoff and replay in S12 with admin actions in S08.

**Accept** — Equivalent submissions produce one logical operation. Reject wrong attempt/correlation/profile, digest and unsupported payload. A crash or retry resumes with verified evidence. Current grades and still-authorized copies remain available when Ingestion is down.

### F12 · Official record resolution and repair

- [ ] Resolve a verified yearly exam number within one Academic Year with independently supported person evidence. Keep permanent BIGINT record identity, annual verified links, unresolved candidates and evidence references separate. Check where supporting evidence came from so repeated imports of the same original evidence cannot independently corroborate a match. Prevent fuzzy-name-only links, reuse of annual numbers across years as permanent IDs, and unauthorized new record creation.
- [ ] Route unknown, ambiguous and conflicting rows to a durable restricted review. Create official records only with unique evidence and audit, and implement or verify audited merge, split or reassignment with transactional uniqueness, dependent projection invalidation and impact review. Coordinate S02 provisional replacement and S08 operator interface.

**Accept** — Same number across different years can resolve distinct people. Ambiguity never writes official marks or links. Verified identity creation and controlled correction preserve links, row evidence and grade ownership rules.

## Exit and handoff

Demo accepted extraction, blocked context and mixed row outcomes, plus a verified identity and collision case. Hand a checksummed manifest, minimum evidence and resolved candidates to S05. Use `services/ingestion/`, `apps/mvp/ingestion.py`, `parser_scope.py`, `identity_repair.py` and PostgreSQL integration tests.
