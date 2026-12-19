GRANT USAGE ON SCHEMA faheem_mvp TO faheem_web, faheem_worker;
SET search_path TO faheem_mvp, public;
GRANT SELECT ON courses, course_aliases, academic_years, exam_sessions, academic_records,
    yearly_exam_identities, publication_scopes, publication_activity, current_grades, derived_academic_states,
    educational_materials, source_revisions, drive_files, faculty_roots, course_resources, telegram_bindings,
    departments, course_offerings, assessment_enrollments, annual_academic_evaluations, academic_policies, publication_versions,
    curriculum_courses, guide_assessment_sources
    TO faheem_web;
GRANT SELECT, INSERT, UPDATE, DELETE ON student_sessions, public.django_session, mvp_rate_limits, identity_challenges TO faheem_web;
GRANT SELECT (academic_record_id, academic_year_id, study_year_id) ON year_end_inputs TO faheem_web;
GRANT INSERT, DELETE ON telegram_bindings TO faheem_web;
GRANT SELECT (id,account_id,course_id,title,category,state,created_at,material_id) ON contributions TO faheem_web;
GRANT SELECT, INSERT, UPDATE ON student_accounts, academic_account_links, record_claim_invitations,
    record_claims, claim_candidates, guide_requests, study_tips TO faheem_web;
GRANT SELECT (id, revision_id, provider_id, revoked_at) ON managed_copies TO faheem_web;
GRANT SELECT, INSERT ON student_reports, material_reports TO faheem_web;
GRANT INSERT ON security_audit, outbox_events, telegram_updates TO faheem_web;
GRANT INSERT ON password_reset_requests TO faheem_web;
GRANT INSERT ON request_latency_samples TO faheem_web;
GRANT SELECT (id) ON outbox_events TO faheem_web;
GRANT INSERT ON academic_records TO faheem_web;
GRANT USAGE, SELECT ON SEQUENCE student_accounts_id_seq, academic_account_links_id_seq,
    security_audit_id_seq, academic_records_id_seq TO faheem_web;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA faheem_mvp TO faheem_worker;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA faheem_mvp TO faheem_worker;
