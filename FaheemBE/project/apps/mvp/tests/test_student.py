import re
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest import skipUnless
from unittest.mock import Mock, patch

import bcrypt
from django.conf import settings
from django.core.management import call_command
from django.db import connection, connections
from django.test import Client, TestCase, TransactionTestCase
from django.utils.timezone import now
from redis import ConnectionError as RedisConnectionError

from .. import identity
from ..support import Rejected, arabic_key, digest, encoded, execute, insert, json_value, one, seal
from ..telegram import accept_update, callback_token, command, dispatch_updates, handle_one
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

    def test_webhook_rejects_oversized_or_non_json_and_ignores_non_private_updates(self):
        headers = {"HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN": "synthetic-secret"}
        with self.settings(MVP_CONFIG={**settings.MVP_CONFIG, "telegram_secret": "synthetic-secret"}):
            self.assertEqual(415, self.client.post("/api/v1/telegram/webhook", data="{}",
                                                  content_type="text/plain", **headers).status_code)
            oversized = '{"update_id":102,"message":{"text":"' + ("x" * 70_000) + '"}}'
            self.assertEqual(413, self.client.post("/api/v1/telegram/webhook", data=oversized,
                                                  content_type="application/json", **headers).status_code)
            for ignored in (
                {"update_id": 103, "message": {"from": {"id": 8888, "is_bot": False},
                                               "chat": {"id": -1001, "type": "group"}, "text": "/help"}},
                {"update_id": 104, "message": {"from": {"id": 8888, "is_bot": True},
                                               "chat": {"id": 8888, "type": "private"}, "text": "/help"}},
                {"update_id": 105, "message": {"from": {"id": 8888, "is_bot": False},
                                               "chat": {"id": 8889, "type": "private"}, "text": "/help"}},
                {"update_id": 106, "callback_query": {"id": "cb-group", "from": {"id": 8888, "is_bot": False},
                                                      "message": {"chat": {"id": -1001, "type": "group"}}, "data": "x"}},
                {"update_id": 107, "callback_query": {"id": "cb-bot", "from": {"id": 8888, "is_bot": True},
                                                      "message": {"chat": {"id": 8888, "type": "private"}}, "data": "x"}},
            ):
                self.assertEqual(204, self.post("telegram/webhook", ignored, **headers).status_code)
        self.assertEqual(0, one("SELECT count(*) AS total FROM faheem_mvp.telegram_updates")["total"])

    def test_unknown_command_returns_role_aware_help_and_resumes_unfinished_update(self):
        insert("telegram_updates", {"update_id": 110, "payload": seal(encoded([8890, "/unknown_cmd", None]).encode())})
        bot = Mock()
        dispatch_updates(bot)
        bot.message.assert_called_once()
        student_help = bot.message.call_args.args[1]
        self.assertIn("/results", student_help)
        self.assertNotIn("/stats", student_help)
        row = one("SELECT completed_at, payload FROM faheem_mvp.telegram_updates WHERE update_id=110")
        self.assertIsNotNone(row["completed_at"])
        self.assertEqual("", row["payload"])
        insert("telegram_admins", {"telegram_id": 8890, "role": "admin", "scopes": json_value(["operations"])})
        admin_help = command(8890, "/unknown_cmd")
        self.assertIn("/stats", admin_help)
        self.assertNotIn("/audit", admin_help)

    def test_signed_callback_enforces_private_actor_expiry_replay_and_live_scope(self):
        insert("telegram_admins", {"telegram_id": 8891, "role": "admin", "scopes": json_value(["operations"])})
        cb = callback_token(8891, "/stats")
        bot = Mock()
        bot.answer_callback.return_value = True

        # Foreign actor, untokened raw command, and expired callback must fail safely.
        accept_update({"update_id": 120, "callback_query": {"id": "cb-foreign", "from": {"id": 8892, "is_bot": False},
                       "message": {"chat": {"id": 8892, "type": "private"}}, "data": cb}})
        self.assertTrue(handle_one(bot))
        bot.answer_callback.assert_called_with("cb-foreign", "تعذّر تنفيذ هذا الإجراء أو انتهت صلاحيته.", show_alert=True)
        bot.message.assert_not_called()

        accept_update({"update_id": 121, "callback_query": {"id": "cb-raw", "from": {"id": 8891, "is_bot": False},
                       "message": {"chat": {"id": 8891, "type": "private"}}, "data": "/stats"}})
        self.assertTrue(handle_one(bot))
        bot.answer_callback.assert_called_with("cb-raw", "تعذّر تنفيذ هذا الإجراء أو انتهت صلاحيته.", show_alert=True)
        bot.message.assert_not_called()

        expired = callback_token(8891, "/stats")
        execute("UPDATE faheem_mvp.telegram_callbacks SET expires_at=now()-interval '1 minute' WHERE digest=%s", (digest(expired),))
        accept_update({"update_id": 122, "callback_query": {"id": "cb-exp", "from": {"id": 8891, "is_bot": False},
                       "message": {"chat": {"id": 8891, "type": "private"}}, "data": expired}})
        self.assertTrue(handle_one(bot))
        bot.answer_callback.assert_called_with("cb-exp", "تعذّر تنفيذ هذا الإجراء أو انتهت صلاحيته.", show_alert=True)
        bot.message.assert_not_called()

        # Genuine callback executes once and cannot be replayed on a new update_id.
        accept_update({"update_id": 123, "callback_query": {"id": "cb-ok", "from": {"id": 8891, "is_bot": False},
                       "message": {"chat": {"id": 8891, "type": "private"}}, "data": cb}})
        self.assertTrue(handle_one(bot))
        bot.answer_callback.assert_called_with("cb-ok", None, show_alert=False)
        bot.message.assert_called_once()
        self.assertIn("الحسابات المسجّلة", bot.message.call_args.args[1])

        accept_update({"update_id": 124, "callback_query": {"id": "cb-replay", "from": {"id": 8891, "is_bot": False},
                       "message": {"chat": {"id": 8891, "type": "private"}}, "data": cb}})
        self.assertTrue(handle_one(bot))
        bot.answer_callback.assert_called_with("cb-replay", "تعذّر تنفيذ هذا الإجراء أو انتهت صلاحيته.", show_alert=True)
        bot.message.assert_called_once()

        # Revoking admin privileges prevents executing an already-issued callback.
        privileged_cb = callback_token(8891, "/stats")
        execute("UPDATE faheem_mvp.telegram_admins SET active=false WHERE telegram_id=8891")
        accept_update({"update_id": 125, "callback_query": {"id": "cb-revoked", "from": {"id": 8891, "is_bot": False},
                       "message": {"chat": {"id": 8891, "type": "private"}}, "data": privileged_cb}})
        self.assertTrue(handle_one(bot))
        bot.answer_callback.assert_called_with("cb-revoked", "تعذّر تنفيذ هذا الإجراء أو انتهت صلاحيته.", show_alert=True)
        bot.message.assert_called_once()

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
        self.assertIn(".visually-hidden", html)
        self.assertIn("<footer>", html)

    def test_u14_configurable_report_labels_and_accessibility_matrix(self):
        import json
        from pathlib import Path
        from .. import reports

        custom = {
            **settings.MVP_CONFIG,
            "report_institution_label": "جامعة دمشق · كلية الهندسة المعلوماتية",
            "report_notice_label": "وثيقة علامة مقرر",
            "report_transcript_label": "السجل الأكاديمي الرسمي",
            "report_footnote_label": "نسخة إلكترونية معدة للتحقق الرسمي.",
        }
        data = {
            "record": {"official_name": "طالب تجريبي", "department": "هندسة البرمجيات"},
            "attempts": [{"course": "الخوارزميات", "academic_year": "2025-2026",
                          "session": "الدورة الأولى", "final_mark": 85}],
            "evaluation": {"result": None},
            "progress": [{"year": "2025-2026", "mean": "85.00", "lowest": 85, "highest": 85, "courses": 1}],
        }
        with self.settings(MVP_CONFIG=custom):
            notice_html = report_html(data, single=True)
            transcript_html = report_html(data, single=False)
        self.assertIn("جامعة دمشق · كلية الهندسة المعلوماتية", notice_html)
        self.assertIn("وثيقة علامة مقرر", notice_html)
        self.assertIn("السجل الأكاديمي الرسمي", transcript_html)
        self.assertIn("نسخة إلكترونية معدة للتحقق الرسمي.", transcript_html)
        self.assertIn(".visually-hidden", transcript_html)

        matrix = reports.accessibility_matrix()
        self.assertEqual([320, 360, 768, 1280], matrix["viewports"])
        self.assertEqual("ar-SY", matrix["locale"])
        self.assertEqual("rtl", matrix["direction"])
        matrix_path = Path(__file__).resolve().parents[5] / "deploy" / "acceptance" / "u14_accessibility_matrix.json"
        doc = json.loads(matrix_path.read_text(encoding="utf-8"))
        self.assertEqual("U14", doc["gate"])
        self.assertEqual(matrix["viewports"], doc["viewports_px"])
        self.assertEqual(matrix["routes"], doc["routes"])


@skipUnless(connection.vendor == "postgresql", "Student workflows require PostgreSQL")
class PreactivationAndAtomicRegistrationTest(TestCase):
    def setUp(self):
        flags = self.settings(
            MVP_PUBLIC_URL="https://faheem.invalid",
            MVP_CONFIG={
                **settings.MVP_CONFIG,
                "academic_reads": True,
                "academic_claims": True,
                "claim_candidate_approval": "synthetic-privacy",
                "phone_verifier_approval": "synthetic",
            },
        )
        flags.enable()
        self.addCleanup(flags.disable)

    def post(self, path, data, **kwargs):
        return self.client.post("/api/v1/" + path, data, content_type="application/json", **kwargs)

    def test_atomic_registration_links_provisional_and_rolls_back_on_link_failure(self):
        verifier = Mock()
        verifier.verify.return_value = "synthetic:phone-proof"
        with patch("apps.mvp.identity.ApprovedPhoneVerifier", return_value=verifier):
            ch = self.post("auth/registration/challenge", {"phone": "0912345694"}).json()["challenge"]
            failed = self.post("auth/registration", {
                "phone": "0912345694", "name": "طالب تجريبي", "password": "synthetic-password-123",
                "challenge": ch, "proof": "ok", "record_mode": "candidate", "candidate": "f" * 64,
            })
            self.assertEqual(422, failed.status_code)
            self.assertEqual(0, one("SELECT count(*) AS total FROM faheem_mvp.student_accounts")["total"])
            self.assertEqual(0, one("SELECT count(*) AS total FROM faheem_mvp.academic_records")["total"])
            self.assertEqual(0, one("SELECT count(*) AS total FROM faheem_mvp.academic_account_links")["total"])
            self.assertEqual(0, one("SELECT count(*) AS total FROM faheem_mvp.security_audit")["total"])
            self.assertEqual(0, one("SELECT count(*) AS total FROM faheem_mvp.outbox_events")["total"])

            ok = self.post("auth/registration", {
                "phone": "0912345694", "name": "طالب تجريبي", "password": "synthetic-password-123",
                "challenge": ch, "proof": "ok", "record_mode": "provisional",
            })
            self.assertEqual(201, ok.status_code)
            auth = {"HTTP_AUTHORIZATION": "Bearer " + ok.json()["token"]}
            result = self.client.get("/api/v1/student/results", **auth).json()
            self.assertEqual("user_submitted", result["record"]["provenance"])
            self.assertEqual("طالب تجريبي", result["record"]["official_name"])

            command(9911, "/register 0912345695")
            handoff = command(9911, "/verify_phone ok").splitlines()[-1]
            tg_bad = self.client.post("/account/telegram/register", {
                "token": handoff, "name": "طالب تيليغرام", "password": "synthetic-password-123",
                "record_mode": "candidate", "candidate": "e" * 64,
            })
            self.assertEqual(422, tg_bad.status_code)
            self.assertIsNone(identity.telegram_account(9911))
            self.assertEqual(1, one("SELECT count(*) AS total FROM faheem_mvp.student_accounts")["total"])

            tg_ok = self.client.post("/account/telegram/register", {
                "token": handoff, "name": "طالب تيليغرام", "password": "synthetic-password-123",
                "record_mode": "provisional",
            })
            self.assertEqual(302, tg_ok.status_code)
            account = identity.telegram_account(9911)
            self.assertIsNotNone(account)
            self.assertEqual(1, one("""
                SELECT count(*) AS total FROM faheem_mvp.academic_account_links l
                JOIN faheem_mvp.academic_records r ON r.id=l.academic_record_id
                WHERE l.account_id=%s AND l.ended_at IS NULL AND r.provenance='user_submitted'
            """, (account,))["total"])

    def test_preactivation_candidate_search_and_atomic_claim_across_api_and_web(self):
        year_id = insert("academic_years", {"start_year": 2025, "label": "2025-2026"}, returning="id")
        record = insert("academic_records", {
            "official_name": "طالب معياري جديد",
            "normalized_name": arabic_key("طالب معياري جديد"),
            "university_id": "UNI-2025",
            "provenance": "faculty",
        }, returning="id")
        insert("yearly_exam_identities", {"academic_year_id": year_id, "exam_number": "7701",
                                          "academic_record_id": record, "evidence_ref": "roster-fixture",
                                          "verified_at": now()})

        verifier = Mock()
        verifier.verify.return_value = "synthetic:phone-proof"
        with patch("apps.mvp.identity.ApprovedPhoneVerifier", return_value=verifier):
            c1 = self.post("auth/registration/challenge", {"phone": "0912345696"}).json()["challenge"]
            c2 = self.post("auth/registration/challenge", {"phone": "0912345697"}).json()["challenge"]
            preview = self.post("auth/registration/candidates", {
                "phone": "0912345696", "challenge": c1, "proof": "once",
                "name": "طالب معياري جديد", "year": 2025, "university_id": "UNI-2025",
            })
            self.assertEqual(200, preview.status_code)
            candidates = preview.json()["candidates"]
            self.assertEqual(1, len(candidates))
            self.assertEqual({"official_name", "academic_year", "department", "candidate"}, set(candidates[0]))
            cand_token = candidates[0]["candidate"]

            # Candidate token is bound to applicant 1's challenge and rolls back applicant 2 completely.
            hijack = self.post("auth/registration", {
                "phone": "0912345697", "name": "طالب معياري جديد", "password": "synthetic-password-123",
                "challenge": c2, "proof": "once", "record_mode": "candidate", "candidate": cand_token,
            })
            self.assertEqual(422, hijack.status_code)
            self.assertFalse(one("SELECT 1 FROM faheem_mvp.student_accounts WHERE phone='0912345697'"))

            # Applicant 1 activates without re-consuming external proof and submits a pending claim atomically.
            done = self.post("auth/registration", {
                "phone": "0912345696", "name": "طالب معياري جديد", "password": "synthetic-password-123",
                "challenge": c1, "record_mode": "candidate", "candidate": cand_token,
            })
            self.assertEqual(201, done.status_code)
            self.assertEqual(2, verifier.verify.call_count)
            acc1 = one("SELECT id FROM faheem_mvp.student_accounts WHERE phone='0912345696'")["id"]
            self.assertEqual("pending", one("SELECT state FROM faheem_mvp.record_claims WHERE account_id=%s AND record_id=%s",
                                            (acc1, record))["state"])
            self.assertIsNotNone(one("SELECT consumed_at FROM faheem_mvp.claim_candidates WHERE digest=%s", (digest(cand_token),))["consumed_at"])

            # Telegram Web handoff pre-activation search + atomic selection.
            command(9922, "/register 0912345698")
            handoff = command(9922, "/verify_phone ok").splitlines()[-1]
            page = self.client.post("/account/telegram/register", {
                "action": "find_candidates", "token": handoff, "name": "طالب معياري جديد",
                "year": 2025, "university_id": "UNI-2025",
            })
            self.assertEqual(200, page.status_code)
            self.assertContains(page, "طالب معياري جديد")
            tg_cand = one("""
                SELECT digest FROM faheem_mvp.claim_candidates
                WHERE challenge_digest=%s AND consumed_at IS NULL
            """, (digest(handoff),))
            self.assertIsNotNone(tg_cand)
            # Extract plaintext token returned in the rendered HTML radio input.
            matched = re.search(r'name="candidate" value="([a-f0-9]{64})"', page.content.decode())
            self.assertIsNotNone(matched)
            submit = self.client.post("/account/telegram/register", {
                "token": handoff, "name": "طالب معياري جديد",
                "password": "synthetic-password-123", "candidate": matched.group(1),
            })
            self.assertEqual(302, submit.status_code)
            acc2 = identity.telegram_account(9922)
            self.assertIsNotNone(acc2)
            self.assertEqual("pending", one("SELECT state FROM faheem_mvp.record_claims WHERE account_id=%s AND record_id=%s",
                                            (acc2, record))["state"])

            # Web /account/register pre-activation search + atomic provisional linkage fallback.
            self.assertEqual(302, self.client.post("/account/register/challenge", {"phone": "0912345693"}).status_code)
            web_page = self.client.post("/account/register", {
                "action": "find_candidates", "name": "طالب غير موجود", "proof": "once", "year": 2025,
            })
            self.assertEqual(200, web_page.status_code)
            self.assertContains(web_page, "لم يُعثر على سجل مطابق")
            web_done = self.client.post("/account/register", {
                "name": "طالب غير موجود", "password": "synthetic-password-123",
                "default_mode": "provisional", "candidate": "",
            })
            self.assertEqual(302, web_done.status_code)
            acc3 = one("SELECT id FROM faheem_mvp.student_accounts WHERE phone='0912345693'")["id"]
            self.assertEqual("user_submitted", one("""
                SELECT r.provenance FROM faheem_mvp.academic_account_links l
                JOIN faheem_mvp.academic_records r ON r.id=l.academic_record_id
                WHERE l.account_id=%s AND l.ended_at IS NULL
            """, (acc3,))["provenance"])

    def test_u06_lost_chat_recovery_reverification_and_session_challenge_parameters(self):
        phone = "0912345689"
        account = insert("student_accounts", {
            "phone": phone, "display_name": "طالب مفقود المحادثة",
            "phone_evidence_ref": "u04:initial", "password_hash": identity._password("old-password-u06-secret"),
        }, returning="id")
        insert("telegram_bindings", {"account_id": account, "telegram_id": 8891})
        stale_session = identity._new_session(account)
        stale_bind = identity.challenge("bind", account)
        stale_reset = identity.challenge("reset", account)

        # Disabled by default / disabled string must fail closed (503) and hide UI block.
        for val in ("", "disabled"):
            with self.settings(MVP_CONFIG={**settings.MVP_CONFIG, "phone_verifier_approval": "u04", "lost_chat_recovery_approval": val}):
                resp = self.post("auth/recovery/lost-chat/challenge", {"phone": phone})
                self.assertEqual(503, resp.status_code)
                self.assertNotIn("student_lost_chat_challenge", self.client.get("/account/recovery").content.decode())

        verifier = Mock()
        verifier.verify.return_value = "u04:reverse_sms:u06proof"
        cfg = {
            **settings.MVP_CONFIG,
            "phone_verifier_approval": "u04-approved",
            "lost_chat_recovery_approval": "u06-phone-reverify",
            "challenge_ttl_minutes": 15,
            "phone_proof_attempts": 2,
        }
        with self.settings(MVP_CONFIG=cfg), patch("apps.mvp.identity.ApprovedPhoneVerifier", return_value=verifier):
            # Same 202 response shape for existing and nonexistent numbers (no phone enumeration).
            ch_known = self.post("auth/recovery/lost-chat/challenge", {"phone": phone})
            ch_unknown = self.post("auth/recovery/lost-chat/challenge", {"phone": "0999888777"})
            self.assertEqual(202, ch_known.status_code)
            self.assertEqual(202, ch_unknown.status_code)
            tok = ch_known.json()["challenge"]

            # Non-matching verifier proof increments proof_attempts up to phone_proof_attempts=2, then 429s.
            verifier.verify.return_value = None
            self.assertEqual(422, self.post("auth/recovery/lost-chat", {
                "phone": phone, "challenge": tok, "proof": "bad-1", "password": "new-password-u06-secret",
            }).status_code)
            self.assertEqual(422, self.post("auth/recovery/lost-chat", {
                "phone": phone, "challenge": tok, "proof": "bad-2", "password": "new-password-u06-secret",
            }).status_code)
            self.assertEqual(429, self.post("auth/recovery/lost-chat", {
                "phone": phone, "challenge": tok, "proof": "bad-3", "password": "new-password-u06-secret",
            }).status_code)

            # Web /account/recovery lost-chat journey: revokes old Telegram chat, sessions, and open challenges.
            verifier.verify.return_value = "u04:reverse_sms:u06proof"
            execute("DELETE FROM faheem_mvp.mvp_rate_limits")
            self.assertEqual(302, self.client.post("/account/recovery/lost-chat/challenge", {"phone": phone}).status_code)
            rec_page = self.client.get("/account/recovery")
            self.assertContains(rec_page, "استعادة الحساب عند فقدان محادثة تيليغرام")
            self.assertContains(rec_page, "/account/recovery/lost-chat")

            done = self.client.post("/account/recovery/lost-chat", {
                "proof": "FH-654321", "password": "new-password-u06-secret",
            })
            self.assertEqual(302, done.status_code)
            self.assertIsNone(identity.bound_telegram(account))
            self.assertEqual(0, one("SELECT count(*) AS total FROM faheem_mvp.student_sessions WHERE account_id=%s", (account,))["total"])
            self.assertEqual(401, self.client.get("/api/v1/student/profile", HTTP_AUTHORIZATION=f"Bearer {stale_session}").status_code)
            with self.assertRaises(Rejected):
                identity.bind(8892, stale_bind)
            with self.assertRaises(Rejected):
                identity.reset_password(stale_reset, "another-password-123")
            self.assertIsNotNone(one("""
                SELECT 1 FROM faheem_mvp.security_audit
                WHERE action='lost_chat_recovered' AND actor_id=%s AND evidence_ref='u04:reverse_sms:u06proof'
            """, (account,)))

            # Student signs in with the new password and binds their replacement Telegram chat 8892.
            new_tok = identity.login(phone, "new-password-u06-secret")
            new_bind = identity.challenge("bind", account)
            identity.bind(8892, new_bind)
            self.assertEqual(8892, identity.bound_telegram(account)["telegram_id"])
            self.assertEqual(account, identity.authenticate(new_tok))


@skipUnless(connection.vendor == "postgresql", "Concurrency checks require PostgreSQL")
class ConcurrentRegistrationTest(TransactionTestCase):
    def setUp(self):
        self.addCleanup(lambda: execute(
            "TRUNCATE faheem_mvp.student_accounts, faheem_mvp.identity_challenges, "
            "faheem_mvp.academic_records, faheem_mvp.outbox_events, "
            "faheem_mvp.security_audit, faheem_mvp.mvp_rate_limits CASCADE"
        ))

    def test_concurrent_equal_canonical_phone_and_replayed_proof_create_at_most_one_account(self):
        verifier = Mock()
        verifier.verify.return_value = "synthetic:phone-proof"
        with self.settings(MVP_CONFIG={**settings.MVP_CONFIG, "academic_claims": True}):
            with patch("apps.mvp.identity.ApprovedPhoneVerifier", return_value=verifier):
                ch_a = identity.begin_registration("0912345699", verifier=verifier)
                ch_b = identity.begin_registration("٠٩١٢٣٤٥٦٩٩", verifier=verifier)

                def attempt(phone, ch):
                    barrier.wait(timeout=10)
                    try:
                        return identity.register(phone, "طالب متزامن", "synthetic-password-123", ch, "ok",
                                                 verifier=verifier, record_mode="provisional")
                    except Rejected as err:
                        return err
                    finally:
                        connections.close_all()

                barrier = Barrier(2)
                with ThreadPoolExecutor(max_workers=2) as pool:
                    outcomes = list(pool.map(lambda args: attempt(*args), [("0912345699", ch_a), ("٠٩١٢٣٤٥٦٩٩", ch_b)]))
                self.assertEqual(1, sum(isinstance(x, str) for x in outcomes))
                self.assertEqual(1, sum(isinstance(x, Rejected) for x in outcomes))
                self.assertEqual(1, one("SELECT count(*) AS total FROM faheem_mvp.student_accounts WHERE phone='0912345699'")["total"])
                self.assertEqual(1, one("SELECT count(*) AS total FROM faheem_mvp.academic_records WHERE provenance='user_submitted'")["total"])

                ch_single = identity.begin_registration("0912345600", verifier=verifier)
                barrier = Barrier(2)
                with ThreadPoolExecutor(max_workers=2) as pool:
                    replay_outcomes = list(pool.map(lambda _: attempt("0912345600", ch_single), range(2)))
                self.assertEqual(1, sum(isinstance(x, str) for x in replay_outcomes))
                self.assertEqual(1, sum(isinstance(x, Rejected) for x in replay_outcomes))
                self.assertEqual(1, one("SELECT count(*) AS total FROM faheem_mvp.student_accounts WHERE phone='0912345600'")["total"])

    def test_u04_live_tls_phone_verifier_completes_web_and_telegram_registration(self):
        import datetime as dt
        import ipaddress
        import json
        import os
        import ssl
        import sys
        import threading
        import urllib.request
        from http.server import HTTPServer
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID

        repo_root = Path(__file__).resolve().parents[5]
        if str(repo_root) not in sys.path:
            sys.path.insert(0, str(repo_root))
        from services.phone_verifier.server import Handler as VerifierHandler, STORE

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
        cert = (
            x509.CertificateBuilder()
            .subject_name(subject).issuer_name(subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=5))
            .not_valid_after(dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
            .sign(key, hashes.SHA256())
        )
        with TemporaryDirectory() as tmp:
            cert_path = Path(tmp) / "verifier.crt"
            key_path = Path(tmp) / "verifier.key"
            cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
            key_path.write_bytes(key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()
            ))
            httpd = HTTPServer(("127.0.0.1", 0), VerifierHandler)
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
            httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
            self.addCleanup(httpd.server_close)
            self.addCleanup(httpd.shutdown)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()

            port = httpd.server_address[1]
            verifier_url = f"https://127.0.0.1:{port}"
            cfg = {
                **settings.MVP_CONFIG,
                "phone_verifier_approval": "u04-reverse-sms-approved",
                "phone_verifier_url": verifier_url,
                "phone_verifier_token": "u04-core-token",
            }
            env = {
                "FAHEEM_PHONE_VERIFIER_TOKEN": "u04-core-token",
                "FAHEEM_INBOUND_SMS_TOKEN": "u04-sim-token",
                "FAHEEM_PHONE_VERIFIER_MODE": "reverse_sms",
                "SSL_CERT_FILE": str(cert_path),
            }
            with self.settings(MVP_CONFIG=cfg), patch.dict(os.environ, env, clear=False):
                # 1) Web registration via real ApprovedPhoneVerifier HTTPS calls
                ch_resp = self.client.post(
                    "/api/v1/auth/registration/challenge",
                    {"phone": "0912345681"}, content_type="application/json",
                )
                self.assertEqual(202, ch_resp.status_code)
                chal = ch_resp.json()["challenge"]

                # Unconfirmed proof fails closed before inbound SIM message arrives
                raw_code = STORE.create("0912345681", chal, mode="reverse_sms")
                early = self.client.post("/api/v1/auth/registration", {
                    "phone": "0912345681", "name": "صالح الحسن", "password": "secure-u04-password",
                    "challenge": chal, "proof": f"FH-{raw_code}",
                }, content_type="application/json")
                self.assertEqual(422, early.status_code)

                # Android SIM forwarder posts inbound SMS from the student's +963912345681 SIM
                req = urllib.request.Request(
                    f"{verifier_url}/v1/inbound/sms",
                    data=json.dumps({"sender": "+963912345681", "text": f"FH-{raw_code}", "message_id": "sim-1"}).encode(),
                    headers={"Authorization": "Bearer u04-sim-token", "Content-Type": "application/json"},
                    method="POST",
                )
                ssl_ctx = ssl.create_default_context(cafile=str(cert_path))
                with urllib.request.urlopen(req, context=ssl_ctx, timeout=5) as resp:
                    self.assertTrue(json.load(resp)["matched"])

                reg_resp = self.client.post("/api/v1/auth/registration", {
                    "phone": "0912345681", "name": "صالح الحسن", "password": "secure-u04-password",
                    "challenge": chal, "proof": f"FH-{raw_code}",
                }, content_type="application/json")
                self.assertEqual(201, reg_resp.status_code)
                ev = one("SELECT phone_evidence_ref FROM faheem_mvp.student_accounts WHERE phone='0912345681'")["phone_evidence_ref"]
                self.assertTrue(ev.startswith("u04:reverse_sms:"))

                # 2) Telegram registration via real ApprovedPhoneVerifier HTTPS calls
                identity.begin_telegram_registration(88404, "0912345682")
                with STORE._lock:
                    tg_chal = next(reversed(STORE._items))
                tg_code = STORE.create("0912345682", tg_chal, mode="reverse_sms")
                req2 = urllib.request.Request(
                    f"{verifier_url}/v1/inbound/sms",
                    data=json.dumps({"sender": "00963912345682", "text": tg_code, "message_id": "sim-2"}).encode(),
                    headers={"Authorization": "Bearer u04-sim-token", "Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req2, context=ssl_ctx, timeout=5) as resp2:
                    self.assertTrue(json.load(resp2)["matched"])
                handoff = identity.verify_telegram_registration(88404, tg_code)
                identity.finish_telegram_registration(handoff, "خالد النوري", "secure-tg-u04-password")
                ev2 = one("SELECT phone_evidence_ref FROM faheem_mvp.student_accounts WHERE phone='0912345682'")["phone_evidence_ref"]
                self.assertTrue(ev2.startswith("u04:reverse_sms:"))
