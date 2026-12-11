# S11 · Source-grounded Zanqa study guides

**Goal** — Generate Arabic study guides with traceable sources and reliable source-only fallback.  
**Delivery leads** — Guide orchestration, Educational Content and platform, with Arabic evaluation and privacy/security review.  
**Entry** — S02 ownership, S07 channel conventions, S09/S10 eligible content and withdrawal events. U18 gates the live model/provider and evaluation.

## Sprint backlog

### F28 · Guide journey, retrieval and citations

- [ ] Accept an authenticated guide request scoped to the current course offering, topic, syllabus or assessment and learning budget. Expose async status and result through supported student channels. Retrieve only authorized excerpts and approved source revisions, including archived material where source policy permits it. Offer an actionable Arabic exam revision plan with direct references to eligible contributions and Faculty material.
- [ ] Validate alignment, citations and claims against the returned excerpts, and flag topics lacking evidence against the approved topic checklist. Distinguish source excerpts and summaries from synthesized advice. Show generation time, cited sources, uncertainty and a way to report an error for review or correction. Track model version, allowed evaluation results, and source and policy revisions with the output. Recheck access on read and invalidate or regenerate guides affected by source or scope changes. On insufficient support, unavailable model or timeout, show a clear status and vetted source links.

**Accept** — Demonstrate a grounded Arabic guide with a generation timestamp, resolvable claim-level citations, topic coverage and missing-topic feedback. Verify assessment scope, report/review, source withdrawal, approved archive behavior and consistent source-only output when generation is unavailable or unsupported.

### F29 · Isolated generation, privacy and budgets

- [ ] Keep inference in a separate private service with scoped workload identity, no write access to academic records and no shared capacity that delays official work. Enforce time, token, concurrency, retry and cost limits per account/service. Keep only purpose-limited redacted request and evaluation traces.
- [ ] Treat document text as untrusted input. Constrain output and permitted instructions, exclude student PII, private grades, credentials and unpublished content, and validate the approved provider/model privacy terms. Design an Arabic evaluation for citations, unsupported claims, abstention, comprehension, and instructions embedded in source text.

**Accept** — Confirm output and access are within authorized scope during adversarial content, quota, timeout and worker-failure tests. Marks remain readable and publishable while guides fail. Obtain the approved generation and Arabic evaluation evidence for S13.

## Exit and handoff

Demo curated sources, guided study steps with Arabic citations, failover and source withdrawal. Use `services/guides/`, `apps/mvp/content.py`, queue/configuration, Telegram and guide templates/tests. Keep local extractive or source-only rehearsal evidence linked to live generation qualification.
