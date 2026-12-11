from unittest import skipUnless
from unittest.mock import Mock, patch

import bcrypt
from django.conf import settings
from django.core.management import call_command
from django.db import connection
from django.test import Client, TestCase
from redis import ConnectionError as RedisConnectionError

from .. import identity
from ..support import Rejected, arabic_key, digest, execute, insert, one
from ..telegram import accept_update, command, handle_one
from ..web_urls import report_html


@skipUnless(connection.vendor == "postgresql", "Student workflows require PostgreSQL")
class StudentAndTelegramTest(TestCase):
    def setUp(self):
        flags = self.settings(MVP_PUBLIC_URL="https://faheem.invalid",
                              MVP_CONFIG={**settings.MVP_CONFIG, "academic_reads": True, "telegram_secret": ""})
        flags.enable()
        self.addCleanup(flags.disable)

    def post(self, path, data, **kwargs):
        return self.client.post("/api/v1/" + path, data, content_type="application/json", **kwargs)

    def test_registration_denies_unapproved_provider_and_consumes_verified_proof_once(self):
        phone = "٠٩١٢٣٤٥٦٧٨"
        path = "auth/registration"
        self.assertEqual(503, self.post(path + "/challenge", {"phone": phone}).status_code)
        verifier = Mock()
        verifier.verify.side_effect = lambda phone, challenge, proof: "synthetic:phone-proof" if proof == "verified-fixture" else None
        with patch("apps.mvp.identity.ApprovedPhoneVerifier", return_value=verifier):
            challenge = self.post(path + "/challenge", {"phone": phone})
            self.assertEqual(202, challenge.status_code)
            body = {"phone": phone, "name": "طالب تجريبي", "password": "synthetic-password-123",
                    "challenge": challenge.json()["challenge"]}
            self.assertEqual(422, self.post(path, {**body, "proof": "no"}).status_code)
            reply = self.post(path, {**body, "proof": "verified-fixture"})
            self.assertEqual(201, reply.status_code)
            self.assertEqual(422, self.post(path, {**body, "proof": "verified-fixture"}).status_code)
        auth = {"HTTP_AUTHORIZATION": "Bearer " + reply.json()["token"]}
        self.assertEqual("0912345678", self.client.get("/api/v1/student/profile", **auth).json()["phone"])
        self.assertEqual(401, self.client.get("/api/v1/student/results").status_code)
        self.assertEqual(204, self.post("auth/logout", {}, **auth).status_code)
        self.assertEqual(401, self.client.get("/api/v1/student/profile", **auth).status_code)

    def test_webhook_requires_configured_secret_and_durably_deduplicates(self):
        path = "telegram/webhook"
        payload = {"update_id": 101, "message": {"from": {"id": 8888, "is_bot": False},
                   "chat": {"id": 8888, "type": "private"}, "text": "/stats"}}
        self.assertEqual(403, self.post(path, payload).status_code)
        with self.settings(MVP_CONFIG={**settings.MVP_CONFIG, "telegram_secret": "synthetic-secret"}):
            self.assertEqual(403, self.post(path, payload).status_code)
            headers = {"HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN": "synthetic-secret"}
            self.assertEqual(204, self.post(path, payload, **headers).status_code)
            self.assertEqual(204, self.post(path, payload, **headers).status_code)
        self.assertEqual(1, one("SELECT count(*) AS total FROM faheem_mvp.telegram_updates")["total"])
        with patch("apps.mvp.telegram.Telegram.message") as send:
            call_command("mvp", "telegram")
            call_command("mvp", "telegram")
            send.assert_called_once()
            self.assertIn("تعذّر", send.call_args.args[1])
        self.assertEqual("", one("SELECT payload FROM faheem_mvp.telegram_updates WHERE update_id=101")["payload"])

    def test_telegram_registration_proof_is_chat_bound_and_handoff_is_single_use(self):
        verifier = Mock()
        verifier.verify.return_value = "synthetic:phone-proof"
        phone = "0912345678"
        form = {"name": "طالب تجريبي", "password": "synthetic-password-for-portal"}
        with self.settings(MVP_CONFIG={**settings.MVP_CONFIG, "phone_verifier_approval": "synthetic"}):
            with patch("apps.mvp.identity.ApprovedPhoneVerifier", return_value=verifier):
                command(8888, "/register " + phone)
                pending = verifier.start.call_args.args[1]
                with self.assertRaises(Rejected):
                    command(8889, "/verify_phone telegram-proof")
                with self.settings(DEBUG=False, MVP_PUBLIC_URL="http://faheem.invalid"):
                    with self.assertRaises(Rejected):
                        command(8888, "/verify_phone telegram-proof")
                verifier.verify.assert_not_called()
                reply = command(8888, "/verify_phone telegram-proof")
                verifier.verify.assert_called_once_with(phone, pending, "telegram-proof")
                handoff = reply.splitlines()[-1]
                self.assertNotEqual(pending, handoff)
                self.assertEqual(422, self.post("auth/registration", {**form, "phone": phone,
                    "challenge": handoff, "proof": "telegram-proof"}).status_code)
                path = "/account/telegram/register"
                self.assertContains(self.client.get(path), 'name="token"')
                self.assertEqual(302, self.client.post(path, {**form, "token": handoff}).status_code)
                self.assertEqual(422, self.client.post(path, {**form, "token": handoff}).status_code)
        account = identity.telegram_account(8888)
        self.assertIsNotNone(account)
        self.assertEqual(phone, identity.profile(account)["phone"])
        self.assertIsNone(identity.telegram_account(8889))

    def test_phone_verification_budget_persists_across_failed_web_and_telegram_requests(self):
        phone, telegram_phone = "0912345678", "0912345679"
        verifier = Mock()
        verifier.verify.side_effect = [None, None, None, Rejected(503)]
        flags = {**settings.MVP_CONFIG, "phone_verifier_approval": "synthetic", "phone_proof_attempts": 2}
        with self.settings(MVP_CONFIG=flags), patch("apps.mvp.identity.ApprovedPhoneVerifier", return_value=verifier):
            web = self.post("auth/registration/challenge", {"phone": phone}).json()
            body = {"phone": phone, "challenge": web["challenge"], "proof": "wrong", "name": "طالب تجريبي",
                    "password": "synthetic-registration-password"}
            for trial, expected in enumerate((422, 422, 429), start=1):
                reply = self.post("auth/registration", body, REMOTE_ADDR=f"192.0.2.{trial}")
                self.assertEqual(expected, reply.status_code)
            command(8801, f"/register {telegram_phone}")
            outgoing = Mock()
            for update_id in range(1, 4):
                accept_update({"update_id": update_id, "message": {"from": {"id": 8801, "is_bot": False},
                    "chat": {"id": 8801, "type": "private"}, "text": "/verify_phone wrong"}})
                self.assertTrue(handle_one(outgoing))
            self.assertIn("الحد الأقصى", outgoing.message.call_args.args[1])
            self.assertEqual(4, verifier.verify.call_count)
            self.assertEqual(2, one("SELECT proof_attempts FROM faheem_mvp.identity_challenges WHERE telegram_id=8801")["proof_attempts"])

    def test_login_limit_applies_to_one_phone_across_ips(self):
        flags = {**settings.MVP_CONFIG, "login_phone_limit": 2}
        body = {"phone": "٠٩١٢٣٤٥٦٧٨", "password": "wrong-password"}
        with self.settings(MVP_CONFIG=flags), patch("apps.mvp.identity._valid_password", return_value=False) as check:
            for trial, expected in enumerate((401, 401, 429), start=1):
                reply = self.post("auth/login", body, REMOTE_ADDR=f"192.0.2.{trial}")
                self.assertEqual(expected, reply.status_code)
            self.assertEqual(2, check.call_count)

    def test_student_read_budget_uses_redis_and_falls_back_to_postgresql(self):
        flags = {**settings.MVP_CONFIG, "redis_read_rate_limits": True, "student_ip_limit": 1}
        queue = Mock()
        queue.eval.side_effect = [1, 0, RedisConnectionError, RedisConnectionError]
        with self.settings(MVP_CONFIG=flags), patch("apps.mvp.http._read_budget_connection", return_value=queue):
            for status in (401, 429, 401, 429):
                self.assertEqual(status, self.client.get("/api/v1/student/profile").status_code)
            self.assertEqual(401, self.post("student/claims", {"code": "a" * 64}).status_code)
        self.assertEqual(4, queue.eval.call_count)
        self.assertIn(":read-budget:", queue.eval.call_args.args[-2])

    def test_academic_api_authorizes_and_reads_in_one_postgresql_statement(self):
        account = insert("student_accounts", {"phone": "0912345678", "display_name": "Fixture",
                         "phone_evidence_ref": "fixture", "password_hash": "unused"}, returning="id")
        name = "طالب تجريبي"
        record = insert("academic_records", {"official_name": name, "normalized_name": arabic_key(name),
                                             "provenance": "faculty"}, returning="id")
        link = insert("academic_account_links", {"account_id": account, "academic_record_id": record,
                                                "evidence_ref": "fixture"}, returning="id")
        token = identity._new_session(account)
        auth = {"HTTP_AUTHORIZATION": f"Bearer {token}"}
        results = "/api/v1/student/results"
        search = "/api/v1/student/record-search"
        flags = {**settings.MVP_CONFIG, "redis_read_rate_limits": True, "request_telemetry": False, "session_idle_minutes": 10}
        queue = Mock()
        queue.eval.return_value = 1
        with self.settings(MVP_CONFIG=flags), patch("apps.mvp.http._read_budget_connection", return_value=queue):
            execute("UPDATE faheem_mvp.student_sessions SET last_used_at=now()-interval '1 minute' WHERE digest=%s", (digest(token),))
            with self.assertNumQueries(1):
                response = self.client.get(results, **auth)
            self.assertEqual(200, response.status_code)
            self.assertEqual(record, response.json()["record"]["id"])
            self.assertEqual("no-store", response["Cache-Control"])
            self.assertTrue(one("SELECT last_used_at=now() AS touched FROM faheem_mvp.student_sessions WHERE digest=%s",
                                (digest(token),))["touched"])
            with self.assertNumQueries(1):
                response = self.client.get(search, {"name": "طالب"}, **auth)
            self.assertEqual([{"id": record, "official_name": name, "provenance": "faculty"}], response.json())
            with self.assertNumQueries(1):
                response = self.client.get("/api/v1/student/profile", **auth)
            self.assertEqual(account, response.json()["id"])
            self.assertEqual([], self.client.get(search, {"name": "مجهول"}, **auth).json())
            self.assertEqual(422, self.client.get(search, {"exam_number": "123"}, **auth).status_code)

            execute("UPDATE faheem_mvp.academic_account_links SET ended_at=now() WHERE id=%s", (link,))
            self.assertIsNone(self.client.get(results, **auth).json()["record"])
            self.assertEqual([], self.client.get(search, **auth).json())
            with self.settings(MVP_CONFIG={**flags, "academic_reads": False}):
                self.assertEqual(503, self.client.get(results, **auth).status_code)
                self.assertEqual(401, self.client.get(results).status_code)

            execute("UPDATE faheem_mvp.student_sessions SET last_used_at=now()-interval '11 minutes' WHERE digest=%s", (digest(token),))
            self.assertEqual(401, self.client.get(results, **auth).status_code)
            execute("UPDATE faheem_mvp.student_sessions SET last_used_at=now(),expires_at=now() WHERE digest=%s", (digest(token),))
            self.assertEqual(401, self.client.get(search, **auth).status_code)
            new_token = identity._new_session(account)
            identity.logout(new_token)
            auth = {"HTTP_AUTHORIZATION": f"Bearer {new_token}"}
            self.assertEqual(401, self.client.get(results, {"page": 0}, **auth).status_code)
            self.assertEqual(401, self.client.get(search, **auth).status_code)

    def test_telegram_recovery_delivers_only_to_the_bound_chat(self):
        account = insert("student_accounts", {"phone": "0912345678", "display_name": "طالب تجريبي",
                         "phone_evidence_ref": "fixture", "password_hash": "unused"}, returning="id")
        insert("telegram_bindings", {"account_id": account, "telegram_id": 8888})
        token = identity._new_session(account)
        self.assertEqual(command(8889, "/account_recovery 0912345678"),
                         command(8889, "/account_recovery 0912345679"))
        send = Mock()
        identity.dispatch_recovery(send)
        send.assert_called_once()
        chat, message = send.call_args.args
        self.assertEqual(8888, chat)
        self.assertEqual(204, self.post("auth/recovery/reset", {"token": message.split()[-1],
            "password": "synthetic-replacement-password"}).status_code)
        self.assertEqual(401, self.client.get("/api/v1/student/profile", HTTP_AUTHORIZATION=f"Bearer {token}").status_code)

    def test_recovery_delivery_cooldown_and_status_are_bound_to_the_verified_chat(self):
        account = insert("student_accounts", {"phone": "0912345680", "display_name": "طالب تجريبي",
                         "phone_evidence_ref": "fixture", "password_hash": "unused"}, returning="id")
        insert("telegram_bindings", {"account_id": account, "telegram_id": 8811})
        send = Mock(return_value="sent")
        command(8811, "/account_recovery")
        identity.dispatch_recovery(send)
        send.assert_called_once()
        self.assertEqual({"state": "sent", "usable": True}, identity.telegram_recovery_status(8811))
        self.assertIn("قبِل تيليغرام", command(8811, "/account_recovery_status"))
        self.assertIn("لا توجد", command(8812, "/account_recovery_status"))
        command(8811, "/account_recovery")
        identity.dispatch_recovery(send)
        send.assert_called_once()
        execute("UPDATE faheem_mvp.password_reset_deliveries SET created_at=now()-interval '3 minutes'")
        known = self.post("auth/recovery", {"phone": "0912345680"})
        unknown = self.post("auth/recovery", {"phone": "0912345681"})
        self.assertEqual((known.status_code, known.content), (unknown.status_code, unknown.content))
        identity.dispatch_recovery(send)
        send.assert_called_once()
        self.assertTrue(identity.telegram_recovery_status(8811)["usable"])
        execute("UPDATE faheem_mvp.mvp_rate_limits SET expires_at=now()-interval '1 minute'")
        command(8811, "/account_recovery")
        send.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            identity.dispatch_recovery(send)
        self.assertEqual({"state": "sending", "usable": True}, identity.telegram_recovery_status(8811))
        execute("UPDATE faheem_mvp.password_reset_deliveries SET updated_at=now()-interval '3 minutes' WHERE state='sending'")
        identity.dispatch_recovery(send)
        self.assertEqual(2, send.call_count)
        self.assertEqual({"state": "unknown", "usable": True}, identity.telegram_recovery_status(8811))
        self.assertEqual(1, one("""
            SELECT count(*) AS total FROM faheem_mvp.identity_challenges WHERE account_id=%s AND consumed_at IS NULL
        """, (account,))["total"])

    def test_recovery_does_not_send_an_old_chat_request_after_binding_changes(self):
        account = insert("student_accounts", {"phone": "0912345682", "display_name": "طالب تجريبي",
                         "phone_evidence_ref": "fixture", "password_hash": "unused"}, returning="id")
        insert("telegram_bindings", {"account_id": account, "telegram_id": 8821})
        command(8821, "/account_recovery")
        execute("UPDATE faheem_mvp.telegram_bindings SET telegram_id=8822 WHERE account_id=%s", (account,))
        send = Mock(return_value="failed")
        identity.dispatch_recovery(send)
        send.assert_not_called()
        command(8822, "/account_recovery")
        identity.dispatch_recovery(send)
        self.assertEqual(8822, send.call_args.args[0])
        self.assertEqual({"state": "failed", "usable": False}, identity.telegram_recovery_status(8822))
        self.assertIsNone(identity.telegram_recovery_status(8821))

    def test_recovery_discards_queued_requests_that_predate_a_password_change(self):
        phone = "0912345683"
        account = insert("student_accounts", {"phone": phone, "display_name": "طالب تجريبي",
                         "phone_evidence_ref": "fixture", "password_hash": identity._password("original-test-password")},
                         returning="id")
        insert("telegram_bindings", {"account_id": account, "telegram_id": 8831})
        identity.queue_recovery(phone)
        identity.change_password(account, "original-test-password", "replacement-test-password")
        send = Mock()
        identity.dispatch_recovery(send)
        send.assert_not_called()
        self.assertIsNone(identity.telegram_recovery_status(8831))

    def test_guest_sees_arabic_portal_and_cannot_read_report(self):
        reply = self.client.get("/")
        self.assertContains(reply, 'lang="ar-SY" dir="rtl"')
        self.assertContains(reply, 'id="main" tabindex="-1"')
        self.assertContains(reply, "السجل الدراسي")
        denied = self.client.get("/report")
        self.assertContains(denied, 'lang="ar-SY" dir="rtl"', status_code=401)
        self.assertContains(denied, "انتقل إلى تسجيل الدخول", status_code=401)
        self.assertEqual("no-store", denied["Cache-Control"])
        invalid = self.client.post("/login", {"phone": "0920012345", "password": "synthetic-invalid-password"})
        self.assertContains(invalid, 'aria-describedby="login-error"', count=2, status_code=401)
        self.assertContains(invalid, 'id="login-error" role="alert"', status_code=401)
        self.assertEqual(403, Client(enforce_csrf_checks=True).post("/login", {}).status_code)

    def test_recovery_hold_blocks_reads_and_webhook_ingress(self):
        with self.settings(MVP_CONFIG={**settings.MVP_CONFIG, "recovery_hold": True}):
            held = self.client.get("/")
            self.assertContains(held, 'lang="ar-SY" dir="rtl"', status_code=503)
            self.assertEqual("no-store", held["Cache-Control"])
            for path in ("/", "/api/v1/health/ready"):
                self.assertEqual(503, self.client.get(path).status_code)
            self.assertEqual(503, self.post("telegram/webhook", {"update_id": 1}).status_code)
            self.assertEqual(200, self.client.get("/up").status_code)

    def test_two_verified_accounts_can_share_a_record_without_sharing_profile_data(self):
        official_name = "طالب معياري"
        record = insert("academic_records", {"official_name": official_name, "normalized_name": arabic_key(official_name),
                        "provenance": "faculty"}, returning="id")
        password = "synthetic-password-123"
        previous_hash = bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=4)).decode().replace("$2b$", "$2y$", 1)
        with self.settings(MVP_CONFIG={**settings.MVP_CONFIG, "academic_claims": True}):
            for phone, name in (("0910000001", "حساب أول"), ("0910000002", "حساب ثان")):
                account = insert("student_accounts", {"phone": phone, "display_name": name,
                                 "phone_evidence_ref": "synthetic-proof", "password_hash": previous_hash}, returning="id")
                login = self.post("auth/login", {"phone": phone, "password": password})
                self.assertEqual(200, login.status_code)
                self.assertTrue(one("SELECT password_hash FROM faheem_mvp.student_accounts WHERE id=%s", (account,))["password_hash"].startswith("pbkdf2_sha256$"))
                auth = {"HTTP_AUTHORIZATION": "Bearer " + login.json()["token"]}
                self.assertEqual(422, self.post("student/claims", {"record_id": record}, **auth).status_code)
                provisional = self.post("student/claims/provisional", {"name": name}, **auth)
                self.assertEqual(201, provisional.status_code)
                code = identity.invite_claim(7777, account, record, "synthetic:faculty-claim")
                claim = self.post("student/claims", {"code": code}, **auth)
                self.assertEqual(202, claim.status_code)
                identity.approve_claim(claim.json()["claim"], 7777, "synthetic:independent-review")
                self.assertEqual(record, one("SELECT replaced_by FROM faheem_mvp.academic_records WHERE id=%s", (provisional.json()["record_id"],))["replaced_by"])
                self.assertEqual(record, self.client.get("/api/v1/student/results", **auth).json()["record"]["id"])
                profile = self.client.get("/api/v1/student/profile?account_id=9999", **auth).json()
                self.assertEqual((name, phone), (profile["display_name"], profile["phone"]))
        self.assertEqual(2, one("SELECT count(*) AS total FROM faheem_mvp.academic_account_links WHERE academic_record_id=%s AND ended_at IS NULL", (record,))["total"])


class ReportTemplateTest(TestCase):
    def test_transcript_renders_arabic_and_preserves_zero(self):
        data = {"record": {"official_name": "طالب تجريبي"}, "attempts": [{"course": "الخوارزميات",
                "academic_year": "2025-2026", "session": "الدورة الأولى", "final_mark": 0}], "evaluation": {"result": None}}
        html = report_html(data)
        self.assertIn('<html lang="ar-SY" dir="rtl">', html)
        self.assertIn("الخوارزميات", html)
        self.assertIn("<bdi>2025-2026</bdi>", html)
        self.assertIn("<bdi>0</bdi>", html)
        self.assertNotIn("المعدل التراكمي", html)
