import logging

from django.conf import settings
from django.core.mail import mail_admins
from django.core.management.base import BaseCommand

logger = logging.getLogger('sofa.monitoring')


class Command(BaseCommand):
    help = 'Отправляет тестовую ошибку во все подключённые каналы мониторинга (журнал, Sentry, почта админам).'

    def handle(self, *args, **options):
        logger.error('Тестовая ошибка мониторинга Sofa.net (manage.py monitoring_test) — всё работает')
        self.stdout.write('Журнал: записано (консоль%s).' % (' и файл' if any(
            h.get('class', '').endswith('RotatingFileHandler') for h in settings.LOGGING['handlers'].values()) else ''))

        if settings.SENTRY_DSN:
            import sentry_sdk
            sentry_sdk.flush(timeout=10)
            self.stdout.write(self.style.SUCCESS('Sentry: событие отправлено — проверьте раздел Issues.'))
        else:
            self.stdout.write(self.style.WARNING('Sentry: не подключён (задайте SENTRY_DSN).'))

        if settings.ADMINS:
            try:
                mail_admins('Тест мониторинга', 'Если вы это читаете, письма об ошибках доходят.', fail_silently=False)
                self.stdout.write(self.style.SUCCESS('Почта: письмо отправлено на %s.' % ', '.join(
                    email for _, email in settings.ADMINS)))
            except Exception as exc:
                self.stdout.write(self.style.ERROR(f'Почта: не удалось отправить ({exc}).'))
        else:
            self.stdout.write(self.style.WARNING('Почта админам: не настроена (задайте DJANGO_ADMINS).'))
