import time
import requests
from django.core.management.base import BaseCommand, CommandError
from django.conf import settings
from apps.telegram_bot.services import TelegramBotService


class Command(BaseCommand):
    help = "تشغيل بوت تليغرام محلياً بنمط الـ Long-Polling (بدون الحاجة لـ Webhook أو نطاق عام)"

    def handle(self, *args, **options):
        if not settings.DEBUG or not settings.LEGACY_FAHEEM_ENABLED:
            raise CommandError("Run 'python manage.py mvp telegram' for queued Telegram updates.")

        bot_service = TelegramBotService()
        if not bot_service.url:
            self.stderr.write(self.style.ERROR(
                "❌ خطأ: لم يتم ضبط TELEGRAM_BOT_TOKEN في ملف .env!\n"
                "يرجى جلب التوكن من @BotFather ووضعه في ملف .env ثم إعادة المحاولة."
            ))
            return

        self.stdout.write(self.style.SUCCESS("🚀 بدء تشغيل بوت تليغرام بنمط Long-Polling..."))
        self.stdout.write("اضغط Ctrl+C لإيقاف البوت في أي وقت.")

        try:
            response = requests.get(f"{bot_service.url}/getWebhookInfo", timeout=5)
            response.raise_for_status()
            state = response.json()
        except (requests.RequestException, ValueError):
            raise CommandError("Telegram webhook state could not be verified.") from None
        if state.get('ok') is not True or state.get('result', {}).get('url'):
            raise CommandError("Use a separate local bot without an active webhook.")

        offset = 0
        while True:
            try:
                # طلب التحديثات باستخدام Long-Polling (انتظار حتى 20 ثانية)
                params = {'offset': offset, 'timeout': 20}
                resp = requests.get(f"{bot_service.url}/getUpdates", params=params, timeout=25)

                if resp.status_code == 200:
                    data = resp.json()
                    for update in data.get('result', []):
                        update_id = update['update_id']
                        # معالجة التحديث عبر نفس منطق البوت المعتمد
                        bot_service.handle_webhook_update(update)
                        offset = update_id + 1
                        self.stdout.write(f"📥 تم استقبال ومعالجة تحديث رقم: {update_id}")

                time.sleep(0.5)

            except KeyboardInterrupt:
                self.stdout.write(self.style.WARNING("\n🛑 تم إيقاف البوت."))
                break
            except (requests.RequestException, ValueError):
                self.stderr.write("تعذّر الاتصال بتليغرام.")
                time.sleep(3)
