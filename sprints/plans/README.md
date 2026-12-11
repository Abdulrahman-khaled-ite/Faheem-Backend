# Faheem sprint implementation plans

Each plan turns its sprint brief into ordered implementation work, names the code and design sources to use, defines the acceptance evidence and records a coverage and consistency review. Use the existing backlog for scope and the verification guide for commands. [Backlog](../backlog.md) · [Verification guide](../verification.md)

1. [S01 · Django and data foundation](01-foundation.md)
2. [S02 · Verified onboarding and Telegram entry points](02-identity-and-telegram.md)
3. [S03 · Drive discovery and managed storage](03-drive-and-storage.md)
4. [S04 · Official PDF ingestion and annual identity](04-marks-ingestion.md)
5. [S05 · Official publication and correction](05-official-publication.md)
6. [S06 · Academic calculations and policy](06-academic-rules.md)
7. [S07 · Arabic student journeys, honours and reports](07-student-journeys.md)
8. [S08 · Telegram administration and operational controls](08-telegram-administration.md)
9. [S09 · Faculty teaching library](09-faculty-library.md)
10. [S10 · Moderated contributions and curated resources](10-contributions-and-resources.md)
11. [S11 · Source-grounded Zanqa guides](11-zanqa-guides.md)
12. [S12 · Operations, security, capacity and restore](12-operational-qualification.md)
13. [S13 · Official marks pilot and full-MVP release](13-pilot-and-release.md)

## Cross-sprint review

- **Coverage** — All 13 briefs and 40 work packages have ordered implementation and acceptance steps. The existing primary mapping accounts for 140 current functional, 89 preserved functional and 26 quality requirements. Each preserved functional requirement retains its original acceptance case. F40 is a release work package validated by the pilot and rollout gates. S13 also consumes the crosswalk for 64 historical stories and 21 defects. [Requirements](../traceability.csv) · [Historical crosswalk](../historical-crosswalk.csv) · [Named cases and decisions](../acceptance-and-decisions.md)
- **Dependencies** — S02 and S03 can start after S01. The marks path hands S03 source/copy evidence to S04 and S05, then S05 provides the publication and staleness contract to S06/S07. S08 can start its role and recovery work after S02 and integrate domain actions when their owners are ready. S09–S11 consume shared storage, channel, rights and revision contracts. S12 can begin platform work after S01 and qualifies marks before the pilot, then the integrated MVP before broad release. S13 prepares cases while implementation proceeds. [Delivery backlog](../backlog.md)
- **Source decisions** — The plans use the working Django Core, marks decision register within its documented scope, the active v2 portfolio for the complete product and the candidate ERD/API material for review. The reconciliation covers Core framework/queue, marks polling, document-level blocking with reliable row fallback, current-only marks versus Faculty teaching archives, durable internal events and terminal external sends, multi-account privacy and the distinct pilot and full release. [Source order and reconciliations](../source-review.md)
- **Evidence still to obtain** — Start implementation, synthetic fixtures and safe rehearsals using documented defaults and candidates. Faculty and provider approvals, physical design/cutover, ranking/disclosure and academic policy, scanner/AI governance, measured production capacity and independent recovery evidence are assigned to their affected work packages. The sprint plans record planned evidence and cite existing results where relevant. [Inputs U01–U22](../questions.md) · [Repository acceptance evidence](../../deploy/acceptance/README.md)
