from django.conf import settings
from django.core.management.base import BaseCommand

from surveys.gigachat import GigaChatError, chat_completion, get_access_token, gigachat_configured


class Command(BaseCommand):
    help = "Check GigaChat OAuth + a tiny chat completion (uses .env credentials)."

    def handle(self, *args, **options):
        if not gigachat_configured():
            self.stderr.write(
                self.style.ERROR(
                    "GigaChat is not configured. Set GIGACHAT_ENABLED=true and "
                    "GIGACHAT_CREDENTIALS in .env"
                )
            )
            return

        self.stdout.write(f"Model: {settings.GIGACHAT_MODEL}")
        self.stdout.write(f"Scope: {settings.GIGACHAT_SCOPE}")
        self.stdout.write(f"Verify SSL: {settings.GIGACHAT_VERIFY_SSL}")
        try:
            token = get_access_token(force_refresh=True)
            self.stdout.write(self.style.SUCCESS(f"OAuth OK (token length={len(token)})"))
            reply = chat_completion(
                [{"role": "user", "content": "Ответь одним словом: работает"}],
                max_tokens=20,
                temperature=0.1,
            )
            self.stdout.write(self.style.SUCCESS(f"Chat OK: {reply}"))
        except GigaChatError as exc:
            self.stderr.write(self.style.ERROR(str(exc)))
            self.stderr.write(
                "If this is an SSL error, install Минцифры certificates or set "
                "GIGACHAT_VERIFY_SSL=false in .env for local testing."
            )
