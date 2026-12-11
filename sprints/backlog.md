# Faheem sprint backlog

**Delivery order** — Establish the Django and data foundation, prove the official publication path, complete all student and operator journeys, and qualify the complete MVP. Sprints are dependency-ordered increments. Team capacity and external evidence determine the calendar.

## Wave 1 · Trusted application foundation

1. [S01 · Django foundation and catalogue](01-foundation.md) · Starts immediately. **F01** runtime, module ownership and contracts. **F02** reference data, curriculum and migration. Exit with a bootable stack and repeatable seed/upgrade. Review U01–U03.
2. [S02 · Verified accounts and Telegram](02-identity-and-telegram.md) · Depends on S01. **F30** Telegram transport and protection. **F03** registration and phone proof. **F04** login and recovery. **F05** claims and relinking. Exit with locally testable secure student journeys. U04–U06 gate real activation and disclosure.

## Wave 2 · Official marks and academic rules

3. [S03 · Drive and managed storage](03-drive-and-storage.md) · Depends on S01 and can run alongside S02. **F06** approved roots and identities. **F07** polling and reconciliation. **F08** source ranking and snapshots. **F09** managed copies and lifecycle. Exit with a verified staged copy and restartable inventory. Review U07/U08.
4. [S04 · Marks ingestion and annual identity](04-marks-ingestion.md) · Depends on S01 and S03 contracts. **F10** authoritative digital PDF extraction. **F11** jobs, attempts, artifacts and manifest. **F12** official identity resolver and repair. Exit with reviewable evidence and repeatable extraction. Review U09/U10.
5. [S05 · Official publication](05-official-publication.md) · Depends on S03/S04 and S01 PostgreSQL constraints. **F13** locked scope and write boundary. **F14** corrections/fallback/no-change. **F15** pending and immediate reads. **F16** derived refresh. **F34** transactional outbox. Exit with the first complete synthetic official-marks slice. Review U05/U08/U11 for copy disclosure, provider ordering and component-only changes.
6. [S06 · Academic rules and year-end evaluation](06-academic-rules.md) · Depends on S01/S05. **F17** authority and activation. **F18** attempt selection and averages. **F19** year-end and assistance. Exit with per-period outcomes and a Faculty worked-case packet. Review U03/U12.

## Wave 3 · Student and operator journeys

7. [S07 · Student Web, Telegram, honours and reports](07-student-journeys.md) · Depends on S02, S05 and S06 contracts. **F20** shared student journeys. **F21** search/profile. **F22** rankings. **F23** Arabic PDF reports. Exit with authorized Arabic journeys and accessibility evidence. Review U05/U13/U14.
8. [S08 · Telegram administration](08-telegram-administration.md) · Depends on S02–S05 and S06 interfaces for policy actions. **F31** roles, recovery and operations console. **F32** audits and alerts. Exit with a scoped operator walkthrough. Review U15.
9. [S09 · Faculty library](09-faculty-library.md) · Depends on S01/S03/S04 and S07 presentation contracts. **F24** automatic Faculty material publishing and archives. **F25** library and verified access. Exit with historical and current verified revisions. Review U07/U16.
10. [S10 · Contributions and curated resources](10-contributions-and-resources.md) · Depends on S02/S03/S08/S09. **F26** moderation and takedown. **F27** software and curated Zanqa. Exit with a human-approved contribution and supported course workspace. Review U16/U17.
11. [S11 · Grounded Zanqa guides](11-zanqa-guides.md) · Depends on S02/S07/S09/S10. **F28** source retrieval and Arabic guides. **F29** isolated provider, quality and safeguards. Exit with a grounded guide and source-only failure mode. Review U18.

## Wave 4 · Qualification and release

12. [S12 · Operational qualification](12-operational-qualification.md) · Infrastructure and evidence preparation starts after S01. Run marks-specific qualification for the pilot and complete integrated qualification for full release. **F33** operations and priority. **F35** recovery/replay. **F36** platform security and telemetry. **F37** retention/restore. **F38** performance. Exit with approved performance, operations and recovery evidence. Review U19/U20.
13. [S13 · Pilot and full MVP](13-pilot-and-release.md) · Acceptance preparation runs throughout. **F39** executable traceability and full-MVP regression. **F40** official pilot and rollout. Execute the limited pilot after marks-specific S01–S08 and S12 work passes. Full release depends on S01–S12 and the signed pilot decision. Review U21/U22.

Commit the work on the critical path first. After S01, stream S02 and S03 in parallel if staffed. Start S08 role/recovery work after the Telegram transport is ready and wire actions as domain contracts stabilize. Start Faculty library work after the Drive/extractor handoff. Run fixture preparation, architecture reconciliation and approval collection before live readiness. Use the [traceability CSV](traceability.csv) for requirement selections, the [acceptance crosswalk](acceptance-and-decisions.md) for gates and named cases, and the [verification guide](verification.md) for runnable checks and evidence.
