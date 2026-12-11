# S09 · Implement the Faculty teaching library

[Sprint brief](../09-faculty-library.md) · [Plan index](README.md)

**Entry** — Use S01 course and year references, S03 sync/copy contracts, S04 teaching routing and S07 student presentation. The existing `content.py` teaching import, catalogue and managed-PDF checks provide the starting point.

## Implementation sequence

1. **F24 — Publish verified Faculty revisions.** Use the scheduled inventory and authorized root rescan to send stable provider ID and observed version to the teaching queue. Resolve canonical Course, offering and Academic Year, original global Study Year, material type and source. Validate the actual teaching PDF in the isolated extractor, stage and verify a private managed copy, then fence and promote the current revision in Educational Content. Maintain origin, version/digest, managed copy and owner audit together. Validate any explicitly approved additional source under the same evidence contract before running it. [FHM-02 BR-PUB-01 and BR-ST-01/02](../../docs/Faheem_MVP_All_PDFs_v2/02_Faheem_Business_Rules.pdf) · [DSD-05 §5](../../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/05_DSD_Interfaces_AI_Operations.md)
2. **F24 — Reconcile current and archived views.** Keep eligible revisions of a canonical course attached to their own Academic Years and use the approved archive rights for visibility. Cover rename/move, revision, confirmed withdrawal and source outage without creating duplicate materials or reclassifying the prior live revision during failed verification. Revoke withdrawn access immediately, hand provider cleanup to the managed lifecycle and invalidate library projections, caches and guide evidence. Keep Faculty content authority separate from S10 student moderation. [DSD-02 §§5, 7, 10](../../docs/Faheem_DSD_Complete_Pack_v0_1/editable_md/02_DSD_Google_Drive_Synchronization.md)
3. **F25 — Deliver one access-checked catalogue.** Reuse the canonical library filters and eligible counts for browser, API and private bot. Navigate by Study Year, Course and Academic Year, then type/file. Include current and archive filtering, bounded search and stable pagination. Apply the approved audience to catalogue metadata, branch counts, preview and download. Give the channels equivalent labels, provenance and authorized links. Include the preserved 300-item proposal in boundary qualification under the agreed limit.
4. **F25 — Serve proven bytes and recover safely.** Stream or stage privately within a bounded provider budget, verifying current ACL/readability, expected copy, length/digest/type and the publication state before response. Use authenticated, revocable links for preview and original download. During outage or integrity failure, return a retryable state without returning partial or stale bytes and enqueue a deduplicated verification/repair action. Keep the catalogue and marks available. Recheck a changed revision or permission before serving a retried download. [Preserved FR-LEC acceptance](../../docs/Faheem_MVP_All_PDFs_v2/01_Faheem_SRS_Requirements.pdf)

## Evidence and handoff

- **F24** — Use `ContentTest` and the teaching validation/archive workflow tests. Run a Faculty upload, duplicate delivery, scoped manual rescan, changed PDF, rename/move and withdrawal. Show the previous eligible Faculty archive and current version in their correct years. Verify that an invalid class, corrupt file, forbidden root and unavailable managed copy cannot publish. Capture E2E-CONT-02, E2E-DRV-03 and Q-PUB-01 teaching evidence.
- **F25** — Verify multiple years/courses, empty branches, limits, authorized preview and original download, consistent metadata, missing permissions, wrong digest, interrupted download, replacement during download and recovery while student results stay available. Repeat against authorized provider folders to close U07/U16. [Verification](../verification.md#s09--faculty-library)
- Give S10 offering and managed-storage contracts, S11 eligible source/revision identifiers and revocation events, and S12 proof of provider access and repair under outage. [Open inputs](../questions.md)

## Plan evaluation

- **Coverage** — Both work packages carry Faculty material from authorized source through automatic activation, revision history, catalogue browsing and a verified download with degraded behavior.
- **Consistency** — Faculty archives are governed by the content policy. Keeping eligible teaching history is compatible with marks Current-Only and S10 withdrawal of superseded student files.
