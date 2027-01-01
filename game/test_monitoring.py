import logging
import tempfile
from io import StringIO
from pathlib import Path
from unittest import mock

import sentry_sdk
from django.core import mail
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import path
from sentry_sdk.transport import Transport

from myproject.mail_handler import SafeAdminEmailHandler
from myproject.monitoring import build_logging, init_sentry, scrub_event


class MemoryTransport(Transport):
    """Вместо отправки в Sentry складывает события в список."""

    def __init__(self, options=None):
        super().__init__(options)
        self.events = []

    def capture_envelope(self, envelope):
        for item in envelope.items:
            event = item.get_event() if hasattr(item, 'get_event') else None
            if event:
                self.events.append(event)


def boom(request):
    # Собираем во время выполнения, чтобы строки не было в исходнике (Sentry прикладывает строки кода).
    secret_email = '@'.join(['player', 'example.com'])  # noqa: F841 — значение должно быть вырезано
    raise RuntimeError('boom for monitoring test')


urlpatterns = [path('boom/', boom)]


class HealthCheckTests(TestCase):
    def test_ok(self):
        response = self.client.get('/healthz/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'status': 'ok'})
        self.assertIn('no-cache', response['Cache-Control'])

    def test_database_down_gives_503(self):
        with mock.patch('myproject.health.connection.cursor', side_effect=RuntimeError('db down')), \
                self.assertLogs('myproject.health', level='ERROR'):
            response = self.client.get('/healthz/')
        self.assertEqual(response.status_code, 503)


class ScrubTests(SimpleTestCase):
    def test_personal_data_removed(self):
        event = {
            'user': {'email': 'a@b.c', 'ip_address': '1.2.3.4'},
            'request': {
                'url': 'https://sofa.example/join/ABCDE/',
                'cookies': {'sessionid': 'x'},
                'data': {'email': 'a@b.c'},
                'env': {'REMOTE_ADDR': '1.2.3.4', 'SERVER_NAME': 'sofa'},
                'headers': {'Cookie': 'sessionid=x', 'X-Forwarded-For': '1.2.3.4', 'User-Agent': 'UA'},
            },
        }
        scrubbed = scrub_event(event, {})
        self.assertNotIn('user', scrubbed)
        request = scrubbed['request']
        self.assertNotIn('cookies', request)
        self.assertNotIn('data', request)
        self.assertNotIn('REMOTE_ADDR', request['env'])
        self.assertEqual(request['headers']['Cookie'], '[Filtered]')
        self.assertEqual(request['headers']['X-Forwarded-For'], '[Filtered]')
        self.assertEqual(request['headers']['User-Agent'], 'UA')
        self.assertEqual(request['url'], 'https://sofa.example/join/ABCDE/')


class LoggingConfigTests(SimpleTestCase):
    def test_console_only_by_default(self):
        config = build_logging()
        self.assertEqual(set(config['handlers']), {'console'})

    def test_file_and_admin_mail_in_production(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = build_logging(log_dir=str(Path(tmp) / 'logs'), admins=True, debug=False)
            self.assertTrue((Path(tmp) / 'logs').is_dir())
        self.assertIn('file', config['handlers'])
        self.assertIn('mail_admins', config['loggers']['django.request']['handlers'])

    def test_no_admin_mail_in_debug(self):
        config = build_logging(admins=True, debug=True)
        self.assertNotIn('mail_admins', config['handlers'])


@override_settings(ROOT_URLCONF=__name__, DEBUG_PROPAGATE_EXCEPTIONS=False)
class SentryIntegrationTests(TestCase):
    """Настоящая ошибка Django доходит до Sentry — без личных данных."""

    def setUp(self):
        self.transport = MemoryTransport()
        init_sentry('https://public@sentry.invalid/1', environment='test')
        sentry_sdk.get_client().transport = self.transport

    def tearDown(self):
        sentry_sdk.init()  # выключаем Sentry для остальных тестов

    def test_unhandled_view_error_is_reported_without_personal_data(self):
        self.client.raise_request_exception = False
        with self.assertLogs('django.request', level='ERROR'):
            response = self.client.get('/boom/', HTTP_COOKIE='sessionid=secret-session')
        self.assertEqual(response.status_code, 500)
        sentry_sdk.flush(timeout=5)

        self.assertTrue(self.transport.events, 'событие не отправлено')
        event = self.transport.events[-1]
        dump = repr(event)
        self.assertIn('boom for monitoring test', dump)
        self.assertNotIn('player@example.com', dump)
        self.assertNotIn('secret-session', dump)
        self.assertNotIn('user', event)

    def test_logged_errors_are_reported(self):
        logging.getLogger('game.consumers').error('Ошибка в обработчике WebSocket')
        sentry_sdk.flush(timeout=5)
        self.assertTrue(any('Ошибка в обработчике WebSocket' in repr(e) for e in self.transport.events))


class MonitoringCommandTests(TestCase):
    def test_command_reports_channels(self):
        out = StringIO()
        with self.assertLogs('sofa.monitoring', level='ERROR'):
            call_command('monitoring_test', stdout=out)
        text = out.getvalue()
        self.assertIn('Журнал: записано', text)
        self.assertIn('Sentry', text)


@override_settings(ADMINS=[('Admin', 'admin@example.com')])
class AdminMailPrivacyTests(TestCase):
    """Сбой при регистрации: письмо администратору приходит, но без данных пользователя."""

    def test_signup_crash_mail_has_no_personal_data(self):
        handler = SafeAdminEmailHandler()
        logger = logging.getLogger('django.request')
        logger.addHandler(handler)
        self.addCleanup(logger.removeHandler, handler)
        self.client.raise_request_exception = False
        error = RuntimeError('Key (email)=(player@example.com) already exists')
        with mock.patch('accounts.views.SignUpForm.save', side_effect=error):
            response = self.client.post('/accounts/signup/?next=/secret-next/', {
                'username': 'secretuser', 'email': 'player@example.com',
                'password1': 'Xk29!sofaPP', 'password2': 'Xk29!sofaPP',
            }, REMOTE_ADDR='203.0.113.7')
        self.assertEqual(response.status_code, 500)
        self.assertEqual(len(mail.outbox), 1)
        text = mail.outbox[0].subject + mail.outbox[0].body
        self.assertIn('RuntimeError', text)
        self.assertIn('POST /accounts/signup/', text)
        self.assertIn('accounts', text)
        for private in ('secretuser', 'player@example.com', 'Xk29!sofaPP', '203.0.113.7', 'secret-next'):
            self.assertNotIn(private, text)

    def test_production_logging_uses_safe_handler(self):
        config = build_logging(admins=True, debug=False)
        self.assertEqual(config['handlers']['mail_admins']['class'],
                         'myproject.mail_handler.SafeAdminEmailHandler')
