import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections, connection, connections
from redis.exceptions import LockError, RedisError

from ... import academic, admin_access, content, ingestion, operations, parser_scope, pilot, recovery, reference, reports, storage
from ...drive import GoogleDrive, register_root, register_roots, verify_drive_configuration
from ...support import Rejected, config, digest, encoded, query, recovery_held
from ...telegram import Telegram, accept_update, dispatch_updates


LOG = logging.getLogger(__name__)


def effects():
    operations.deliver_effects(Telegram().message)


def contributions():
    approved = query("""
        SELECT id FROM faheem_mvp.contributions WHERE state='approved' AND
          (scanned_at IS NULL OR scanned_at<now()-interval '5 minutes')
        ORDER BY scanned_at NULLS FIRST,created_at,id LIMIT 20
    """)
    for item in approved:
        try:
            content.publish_contribution(item["id"], Telegram(), GoogleDrive())
        except Exception:
            LOG.warning("Contribution publication delayed for %s", item["id"])


PERIODIC = {
    "scan": operations.scan,
    "rescan": lambda: operations.scan(requested_only=True),
    "reconcile-copies": storage.reconcile_copies,
    "dispatch-marks": operations.dispatch_marks,
    "reports": lambda: reports.process_reports(Telegram().document),
    "effects": effects,
    "telegram": lambda: dispatch_updates(Telegram()),
    "guides": operations.enqueue_guides,
    "contributions": contributions,
    "faculty-materials": content.process_teaching,
    "retention": operations.run_retention,
    "monitor": operations.monitor_operations,
}


def run_periodic(name, lock_seconds):
    close_old_connections()
    try:
        if recovery_held():
            return
        if name in {"scan", "rescan", "effects", "guides", "monitor"}:
            PERIODIC[name]()
        else:
            with operations.queue_connection().lock(operations.queue_key("schedule:" + name),
                                                   timeout=lock_seconds, blocking=False):
                PERIODIC[name]()
    except LockError:
        return
    except Exception as error:
        LOG.warning("Scheduled %s failed (%s)", name, type(error).__name__)
    finally:
        connections.close_all()


def scheduler():
    intervals = {"scan": 60 * max(1, min(59, config("poll_interval_minutes"))), "rescan": 30, "reconcile-copies": 300,
                 "dispatch-marks": 15, "monitor": 60,
                 "reports": 30, "effects": 60, "telegram": 10, "guides": 60, "contributions": 300,
                 "faculty-materials": 30, "retention": 900}
    locks = {"scan": 900, "rescan": 900, "reconcile-copies": 900, "effects": 300,
             "dispatch-marks": 60, "monitor": 60,
             "reports": 300, "telegram": 300, "guides": 300, "contributions": 900, "faculty-materials": 900, "retention": 1800}
    next_run = dict.fromkeys(intervals, 0)
    running = {}
    with ThreadPoolExecutor(max_workers=len(intervals), thread_name_prefix="faheem-schedule") as pool:
        while True:
            now = time.monotonic()
            for name, interval in intervals.items():
                if now >= next_run[name] and (name not in running or running[name].done()):
                    running[name] = pool.submit(run_periodic, name, locks[name])
                    next_run[name] = now + interval
            time.sleep(1)


def worker(kind):
    process = {"marks": ingestion.process_marks, "guides": content.process_guide}[kind]
    queue = operations.queue_connection()
    while True:
        close_old_connections()
        try:
            if recovery_held():
                time.sleep(2)
                continue
            entry = queue.brpop(operations.queue_key(kind), timeout=5)
            if entry:
                try:
                    item = str(UUID(entry[1]))
                except ValueError:
                    LOG.warning("Discarded malformed %s queue entry", kind)
                    continue
                process(item)
        except RedisError:
            LOG.warning("Redis unavailable for %s worker", kind)
            time.sleep(3)
        except Exception as error:
            LOG.warning("%s worker deferred an operation (%s)", kind, type(error).__name__)
            time.sleep(1)


def webhook(action):
    telegram = Telegram()
    if action == "remove":
        result = telegram.call("deleteWebhook", {"drop_pending_updates": False}) or {}
        if result.get("ok") is not True:
            raise CommandError("Webhook removal unavailable.")
        return "Webhook removed."
    if action == "status":
        result = telegram.call("getWebhookInfo", {}) or {}
        if result.get("ok") is not True:
            raise CommandError("Webhook unavailable.")
        return f"Pending Telegram updates: {result.get('result', {}).get('pending_update_count', 'unknown')}"
    url = settings.MVP_PUBLIC_URL.rstrip("/") + "/api/v1/telegram/webhook"
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or not config("telegram_secret"):
        raise CommandError("Configure the approved HTTPS URL and webhook secret.")
    result = telegram.call("setWebhook", {"url": url, "secret_token": config("telegram_secret"),
                                          "allowed_updates": ["message", "callback_query"]}) or {}
    if result.get("ok") is not True:
        raise CommandError("Webhook setup unavailable.")
    return "Webhook installed."


def poll_telegram(*, once=False):
    token = config("telegram_polling_token")
    if not settings.DEBUG or not token or token == config("telegram_token") or recovery_held():
        raise CommandError("Local polling requires development, a separate bot token and an open test database.")
    telegram = Telegram(token)
    webhook_info = telegram.call("getWebhookInfo", {}) or {}
    if webhook_info.get("ok") is not True or webhook_info.get("result", {}).get("url"):
        raise CommandError("Choose a local test bot without an installed webhook.")
    offset = 0
    while not recovery_held():
        response = telegram.call("getUpdates", {"offset": offset, "timeout": 5,
                                              "allowed_updates": ["message", "callback_query"]}) or {}
        if response.get("ok") is not True:
            if once:
                raise CommandError("Local Telegram polling is unavailable.")
            time.sleep(3)
            continue
        for update in response.get("result", []):
            accept_update(update)
            offset = max(offset, update["update_id"] + 1)
        dispatch_updates(telegram)
        reports.process_reports(telegram.document)
        if once:
            return


class Command(BaseCommand):
    help = "Run Faheem publication, delivery, recovery and maintenance operations."

    def add_arguments(self, parser):
        commands = parser.add_subparsers(dest="action", required=True)
        for action in (*PERIODIC, "scheduler", "status", "metrics", "drive-preflight", "admin-status"):
            commands.add_parser(action)
        commands.add_parser("worker").add_argument("kind", choices=["marks", "guides"])
        commands.add_parser("telegram-webhook").add_argument("operation", choices=["status", "install", "remove"])
        commands.add_parser("telegram-poll").add_argument("--once", action="store_true")
        admin = commands.add_parser("bootstrap-admin")
        admin.add_argument("telegram_id", type=int)
        admin.add_argument("evidence")
        for action in ("reference-import", "roster-import", "enrollment-import", "register-root", "register-roots", "register-profile", "stage-policy", "bootstrap-owners"):
            import_parser = commands.add_parser(action)
            import_parser.add_argument("file", type=Path)
            import_parser.add_argument("--dry-run", action="store_true")
        for action in ("pilot-verify", "verify-worked-cases"):
            commands.add_parser(action).add_argument("file", type=Path)
        checkpoint = commands.add_parser("checkpoint")
        checkpoint.add_argument("--verify", type=Path)
        checkpoint.add_argument("--version", type=int, choices=operations.CHECKPOINT_VERSIONS,
                                default=operations.CURRENT_CHECKPOINT_VERSION)
        commands.add_parser("recovery-prepare").add_argument("checkpoint", type=Path)
        commands.add_parser("recovery-evidence").add_argument("subject")
        commands.add_parser("operation-status").add_argument("operation_id", type=UUID)

    def handle(self, *args, **options):
        action = options["action"]
        if action == "telegram-webhook":
            return webhook(options["operation"])
        if connection.vendor != "postgresql":
            raise CommandError("Faheem operations require PostgreSQL.")
        try:
            if action == "reconcile-copies":
                if not recovery_held():
                    return encoded(storage.reconcile_copies())
                return None
            if action in PERIODIC:
                if not recovery_held():
                    PERIODIC[action]()
            elif action == "scheduler":
                scheduler()
            elif action == "worker":
                worker(options["kind"])
            elif action == "status":
                return encoded(operations.status())
            elif action == "metrics":
                return encoded(operations.operational_metrics())
            elif action == "drive-preflight":
                return encoded(verify_drive_configuration())
            elif action == "admin-status":
                return encoded(admin_access.admin_inventory())
            elif action == "operation-status":
                result = operations.operation_status(options["operation_id"], include_deliveries=True)
                if result is None:
                    raise CommandError("Operation unavailable.")
                return encoded(result)
            elif action == "telegram-poll":
                poll_telegram(once=options["once"])
            elif action == "bootstrap-admin":
                admin_access.bootstrap_admin(options["telegram_id"], options["evidence"])
            elif action == "checkpoint":
                if not options["verify"]:
                    return encoded(operations.checkpoint(options["version"]))
                if not operations.verify_checkpoint(json.loads(options["verify"].read_bytes())):
                    raise CommandError("Recovery evidence differs from the independent checkpoint.")
                return "Recovery checkpoint matches."
            elif action == "recovery-prepare":
                expected = json.loads(options["checkpoint"].read_bytes())
                return encoded(recovery.prepare_restore(expected))
            elif action == "recovery-evidence":
                return encoded(operations.recovery_evidence(options["subject"]))
            else:
                raw = options["file"].read_bytes()
                payload = json.loads(raw)
                if action == "pilot-verify":
                    result = pilot.verify_publication(payload)
                    if not result["matched"]:
                        self.stdout.write(encoded(result))
                        raise CommandError("The published scope differs from expected pilot evidence.")
                    return encoded(result)
                if action == "verify-worked-cases":
                    result = academic.verify_worked_cases(payload)
                    if not result["matched"]:
                        self.stdout.write(encoded(result))
                        raise CommandError("One or more worked academic policy cases failed verification.")
                    return encoded(result)
                if action == "reference-import":
                    fn = reference.preview_catalogue if options.get("dry_run") else reference.import_catalogue
                    return encoded(fn(payload, digest(raw)))
                if action == "roster-import":
                    if options.get("dry_run"):
                        return encoded(reference.preview_roster(payload, digest(raw)))
                    count = reference.import_roster(payload, digest(raw))
                    return f"New annual identities: {count}"
                if action == "enrollment-import":
                    if options.get("dry_run"):
                        return encoded(reference.preview_enrollments(payload, digest(raw)))
                    return f"Updated enrollment records: {reference.import_enrollments(payload, digest(raw))}"
                if action == "register-profile":
                    result = parser_scope.register_profile(payload, dry_run=bool(options.get("dry_run")))
                    return encoded(result) if options.get("dry_run") else "Parser profile approved for the assessment scope."
                if action == "register-root":
                    result = register_root(payload, dry_run=bool(options.get("dry_run")))
                    return encoded(result) if options.get("dry_run") else "Faculty root registered. A publication administrator can enable it in Telegram."
                if action == "register-roots":
                    return encoded(register_roots(payload, dry_run=bool(options.get("dry_run"))))
                if action == "bootstrap-owners":
                    entries = payload.get("owners") if isinstance(payload, dict) else payload
                    return encoded(admin_access.bootstrap_owners(entries, dry_run=bool(options.get("dry_run"))))
                result = academic.stage_policy(payload, dry_run=bool(options.get("dry_run")))
                return encoded(result) if options.get("dry_run") else str(result)
        except Rejected as error:
            raise CommandError(error.code or f"Operation declined ({error.status}).") from None
        except (OSError, ValueError):
            raise CommandError("Unable to read the supplied operation document.") from None
        except KeyboardInterrupt:
            return None
