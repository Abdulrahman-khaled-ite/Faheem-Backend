# S10 · Student contributions, study tips and curated resources

**Goal** — Publish reviewed community material and curated course support with enforceable rights, safety and withdrawal controls.  
**Delivery leads** — Educational Content, Telegram moderation and Web/API, with rights and safeguarding review.  
**Entry** — S02 student identity, S03 verified Platform storage, S08 authorized operator roles and S09 catalogue/revision model. U16 and U17 gate live publication.

## Sprint backlog

### F26 · Human moderation, publication and takedown

- [ ] Direct student submissions to a human Telegram Admin workflow. Capture course, material type, attachment or summary, authorship, permitted attribution, license/rights, reason and timestamps. Enforce input limits and isolated quarantine, content/malware verification and private review before publishing. Expose status only to an authorized student or reviewer.
- [ ] Place approved files alongside lectures for the current academic year's course offering. Let authorized students preview supported formats and download the verified originals. Show the consented student display name and submission date while keeping private account fields out of listings and downloads.
- [ ] Let verified students submit text-only tips through Web or Telegram into the human moderation workflow. Link tips to the canonical course and allow submission without selecting a calendar year. Preserve the Academic Year of existing tips as provenance where available. Reject attachments on the tips path and provide approve, reject and withdraw actions.
- [ ] Support receiving, scanning, pending admin review, approve, reject, copy verification, publication, replacement, report, takedown and deletion verification with audit. Apply the approved file signature allowlist, upload quotas and quarantine expiry. Queue reports with the applicable copyright, rights and appeal process. Keep contributions distinct from Faculty content and official marks. Revoke superseded student files and downstream listings, caches and guide eligibility, and carry deletion evidence to S12.

**Accept** — Unreviewed, unsafe, duplicate, rejected and unauthorized material stays private. Exercise the complete Telegram moderation loop with scanner receipts, wrong signature, over-limit and expired quarantine cases, approved preview/download, name and date attribution, report, rights withdrawal, unreachable copy and verified deletion. Verify tip submission from both channels and tip visibility for the same course across two Academic Years.

### F27 · Educational software and curated Zanqa workspace

- [ ] Let students contribute setup guides for the current offering's required software and environment, with ordered installation steps, approved external links and optional bounded attachments. Accept the written contribution through Web or Telegram and route file handoff and review through F26. Publish and withdraw approved entries through the curated Web/API/Telegram directory.
- [ ] Build a Zanqa workspace for the course's current Academic Year offering. Curate student experiences, concise notes, key files, recurring past-exam questions and important concepts where eligible material supports them. Organize them for the documented two-to-three-day exam revision use case. Show sources, hand the eligible set to S11 and retain the curated experience during generation outages.

**Accept** — A student submits a current-offering software guide with ordered steps and can see the approved version across channels. A withdrawn or rejected link is excluded. Verify that Zanqa shows eligible source categories and excludes unrelated course/year material. Test paging and keyboard search.

## Exit and handoff

Demo private intake, human approval, published attribution, a student report, withdrawal, and the course software/Zanqa views. Deliver approved moderation and source eligibility evidence, and pass source revisions and withdrawal events to S11/S12. Use `apps/mvp/content.py`, `telegram.py`, `storage.py` and the content/moderation tests.
