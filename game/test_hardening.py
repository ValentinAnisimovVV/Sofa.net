"""Тесты надёжности и защиты: ограничения, переподключение, таймер, очистка, вход, экран для зала."""
from datetime import timedelta
from io import StringIO
from pathlib import Path

from channels.db import database_sync_to_async
from channels.testing import WebsocketCommunicator
from django.conf import settings
from django.contrib.auth.models import AnonymousUser, User
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from quizzes.models import Question, Quiz, Round

from . import consumers, services
from .models import GameSession, Player
from .ratelimit import TokenBucket, WindowCounter
from .services import GameError
from .tests import _as_user, _receive_state, _receive_type, make_quiz


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class RateLimitTests(SimpleTestCase):
    def test_token_bucket_allows_burst_then_refills(self):
        clock = FakeClock()
        bucket = TokenBucket(capacity=3, rate=1, clock=clock)
        self.assertEqual([bucket.allow() for _ in range(4)], [True, True, True, False])
        clock.now += 2
        self.assertEqual([bucket.allow() for _ in range(3)], [True, True, False])

    def test_window_counter_counts_per_key_within_window(self):
        clock = FakeClock()
        counter = WindowCounter(limit=2, window=60, clock=clock)
        self.assertFalse(counter.hit('a'))
        self.assertFalse(counter.hit('a'))
        self.assertTrue(counter.hit('a'))          # третье событие за минуту — превышение
        self.assertTrue(counter.over_limit('a'))
        self.assertFalse(counter.over_limit('b'))  # другой ключ не затронут
        clock.now += 61
        self.assertFalse(counter.over_limit('a'))  # окно прошло


class HardeningServiceTests(TestCase):
    def setUp(self):
        self.host = User.objects.create_user('host', password='x')
        self.quiz, self.q_buzz, self.q_text = make_quiz(self.host)
        self.session = services.create_session(self.quiz, self.host)
        self.anya, _ = services.join_player(self.session.id, 'Аня')
        self.boris, _ = services.join_player(self.session.id, 'Борис')
        services.start_game(self.session.id)

    def test_kicking_the_player_who_buzzed_reopens_the_question(self):
        services.open_question(self.session.id)
        services.press_buzzer(self.session.id, self.anya.id)
        services.kick_player(self.session.id, self.anya.id)

        self.session.refresh_from_db()
        self.assertEqual(self.session.phase, 'open')  # вопрос не завис
        self.assertIsNotNone(services.press_buzzer(self.session.id, self.boris.id))

    def test_kicking_after_deadline_reveals_instead_of_reopening(self):
        services.open_question(self.session.id)
        services.press_buzzer(self.session.id, self.anya.id)
        GameSession.objects.filter(pk=self.session.id).update(deadline=timezone.now() - timedelta(seconds=1))
        services.kick_player(self.session.id, self.anya.id)

        self.session.refresh_from_db()
        self.assertEqual(self.session.phase, 'revealed')

    def test_kicking_a_bystander_does_not_touch_the_question(self):
        services.open_question(self.session.id)
        services.press_buzzer(self.session.id, self.anya.id)
        services.kick_player(self.session.id, self.boris.id)

        self.session.refresh_from_db()
        self.assertEqual(self.session.phase, 'locked')

    def test_closing_a_stale_socket_does_not_mark_player_offline(self):
        player, _ = services.join_player(self.session.id, 'Вера', channel_name='old-socket')
        # Телефон переподключился: новый сокет занял место старого.
        services.join_player(self.session.id, 'Вера', token=str(player.token), channel_name='new-socket')

        self.assertFalse(services.release_connection(player.id, 'old-socket'))
        player.refresh_from_db()
        self.assertTrue(player.is_connected)

        self.assertTrue(services.release_connection(player.id, 'new-socket'))
        player.refresh_from_db()
        self.assertFalse(player.is_connected)

    @override_settings(GAME_MAX_PLAYERS=2)
    def test_player_limit_blocks_new_players_but_not_reconnects(self):
        with self.assertRaises(GameError):
            services.join_player(self.session.id, 'Третий')
        player, reconnected = services.join_player(self.session.id, 'x', token=str(self.anya.token))
        self.assertTrue(reconnected)
        self.assertEqual(player.id, self.anya.id)

    def test_open_deadline_only_for_open_question(self):
        self.assertIsNone(services.open_deadline(self.session.id))
        _, question = services.open_question(self.session.id)
        question_id, deadline = services.open_deadline(self.session.id)
        self.assertEqual(question_id, question.id)
        self.assertGreater(deadline, timezone.now())
        services.reveal_question(self.session.id)
        self.assertIsNone(services.open_deadline(self.session.id))

    def test_cleanup_removes_only_old_sessions(self):
        old_finished = services.create_session(self.quiz, self.host)
        services.finish_game(old_finished.id)
        GameSession.objects.filter(pk=old_finished.id).update(finished_at=timezone.now() - timedelta(days=10))

        recent_finished = services.create_session(self.quiz, self.host)
        services.finish_game(recent_finished.id)

        abandoned = services.create_session(self.quiz, self.host)
        GameSession.objects.filter(pk=abandoned.id).update(created_at=timezone.now() - timedelta(days=2))

        result = services.cleanup_sessions(finished_days=7, stale_hours=24)
        self.assertEqual(result, {'finished': 1, 'abandoned': 1})
        remaining = set(GameSession.objects.values_list('id', flat=True))
        self.assertEqual(remaining, {self.session.id, recent_finished.id})

    def test_cleanup_command_runs(self):
        out = StringIO()
        call_command('cleanup_sessions', stdout=out)
        self.assertIn('Удалено игр', out.getvalue())


class QuizValidationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('author', password='x')
        self.quiz = Quiz.objects.create(title='Квиз', author=self.user)

    def test_quiz_without_rounds_is_not_ready(self):
        self.assertEqual(self.quiz.validation_problems(), ['В квизе нет раундов'])
        with self.assertRaises(GameError):
            services.create_session(self.quiz, self.user)

    def test_empty_round_and_missing_answer_are_reported(self):
        Round.objects.create(quiz=self.quiz, order=1, round_type='buzzer', title='Пустой')
        text_round = Round.objects.create(quiz=self.quiz, order=2, round_type='sync', title='Текст')
        Question.objects.create(round=text_round, order=1, text='Без ответа')

        problems = self.quiz.validation_problems()
        self.assertEqual(len(problems), 2)
        self.assertTrue(any('пуст' in p for p in problems))
        self.assertTrue(any('правильный ответ' in p for p in problems))

    def test_buzzer_question_does_not_need_an_answer(self):
        buzz_round = Round.objects.create(quiz=self.quiz, order=1, round_type='buzzer', title='Кнопка')
        Question.objects.create(round=buzz_round, order=1, text='Вопрос')
        self.assertEqual(self.quiz.validation_problems(), [])

    def test_question_clean_rejects_text_round_without_answer(self):
        from django.core.exceptions import ValidationError
        text_round = Round.objects.create(quiz=self.quiz, order=1, round_type='sync', title='Текст')
        with self.assertRaises(ValidationError) as ctx:
            Question(round=text_round, order=1, text='Без ответа').full_clean()
        self.assertIn('correct_answer', ctx.exception.message_dict)

    def test_question_clean_rejects_bad_acceptable_answers(self):
        from django.core.exceptions import ValidationError
        buzz_round = Round.objects.create(quiz=self.quiz, order=1, round_type='buzzer', title='Кнопка')
        with self.assertRaises(ValidationError) as ctx:
            Question(round=buzz_round, order=1, text='Вопрос', acceptable_answers={'a': 1}).full_clean()
        self.assertIn('acceptable_answers', ctx.exception.message_dict)

    def test_zero_time_limit_is_rejected(self):
        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError) as ctx:
            Round(quiz=self.quiz, order=1, round_type='buzzer', title='Р', time_limit=0).full_clean()
        self.assertIn('time_limit', ctx.exception.message_dict)


class AccessAndPagesTests(TestCase):
    def setUp(self):
        self.host = User.objects.create_user('host', password='x')
        self.quiz, _, _ = make_quiz(self.host)
        self.session = services.create_session(self.quiz, self.host)

    def test_non_staff_host_can_log_in_and_open_quiz_list(self):
        User.objects.create_user('plain', password='s3cret-pass')
        response = self.client.post('/accounts/login/', {'username': 'plain', 'password': 's3cret-pass'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], '/quizzes/')
        self.assertEqual(self.client.get('/quizzes/').status_code, 200)

    def test_anonymous_is_redirected_to_our_login_page(self):
        response = self.client.get('/quizzes/')
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response['Location'].startswith('/accounts/login/'))
        self.assertEqual(self.client.get('/accounts/login/').status_code, 200)

    def test_invalid_quiz_cannot_be_launched(self):
        broken = Quiz.objects.create(title='Пустой квиз', author=self.host)
        self.client.force_login(self.host)
        before = GameSession.objects.count()
        response = self.client.post('/api/sessions/', {'quiz_id': broken.id}, follow=True)
        self.assertEqual(GameSession.objects.count(), before)
        self.assertContains(response, 'Квиз не готов')

    def test_quiz_list_shows_problems_and_disables_launch(self):
        Quiz.objects.create(title='Пустой квиз', author=self.host)
        self.client.force_login(self.host)
        response = self.client.get('/quizzes/')
        self.assertContains(response, 'В квизе нет раундов')
        self.assertContains(response, 'disabled')

    def test_room_screen_is_read_only_page(self):
        response = self.client.get(f'/screen/{self.session.join_code.lower()}/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.session.join_code)
        self.assertContains(response, 'screen.js')
        self.assertNotContains(response, 'host.js')
        self.assertNotContains(response, str(self.session.id))

    def test_host_page_links_to_room_screen(self):
        self.client.force_login(self.host)
        response = self.client.get(f'/host/{self.session.id}/')
        self.assertContains(response, f'/screen/{self.session.join_code}/')

    def test_unknown_room_screen_is_404(self):
        self.assertEqual(self.client.get('/screen/ZZZZZ/').status_code, 404)

    def test_home_page_uses_brand_logo_and_favicon(self):
        response = self.client.get('/')
        self.assertContains(response, 'brand/logo-dark.png')
        self.assertContains(response, 'brand/favicon.svg')
        self.assertContains(response, 'name="theme-color"')

    def test_room_screen_scales_for_projector(self):
        response = self.client.get(f'/screen/{self.session.join_code}/')
        self.assertContains(response, '<html lang="ru" class="screen">')

    def test_player_page_does_not_use_projector_scale(self):
        response = self.client.get(f'/join/{self.session.join_code}/')
        self.assertNotContains(response, 'class="screen"')
        self.assertContains(response, 'id="finished"')  # итоги игрока


class JoinByCodeTests(TestCase):
    """Форма «Код комнаты» на главной."""

    def setUp(self):
        from . import views
        views.JOIN_FAIL_LIMITER._events.clear()
        self.host = User.objects.create_user('host', password='x')
        self.quiz, _, _ = make_quiz(self.host)
        self.session = services.create_session(self.quiz, self.host)

    def test_home_has_join_form(self):
        response = self.client.get('/')
        self.assertContains(response, 'action="/join/"')
        self.assertContains(response, 'name="code"')

    def test_known_code_redirects_to_player_page(self):
        code = f' {self.session.join_code.lower()} '
        response = self.client.get('/join/', {'code': code})
        self.assertRedirects(response, f'/join/{self.session.join_code}/')

    def test_unknown_code_returns_home_with_message(self):
        response = self.client.get('/join/', {'code': 'ZZZZZ'}, follow=True)
        self.assertContains(response, 'Игра с кодом ZZZZZ не найдена')

    def test_empty_code_goes_home(self):
        self.assertRedirects(self.client.get('/join/'), '/')

    def test_guessing_codes_is_rate_limited(self):
        for _ in range(11):
            self.client.get('/join/', {'code': 'ZZZZZ'})
        response = self.client.get('/join/', {'code': self.session.join_code}, follow=True)
        self.assertContains(response, 'Слишком много попыток')


class LaunchReadinessTests(TestCase):
    """Публичные страницы для запуска: юридические, SEO и файлы деплоя."""

    def test_legal_pages_render_and_are_linked_from_home_and_signup(self):
        for url, title in (('/privacy/', 'Политика конфиденциальности'), ('/terms/', 'Условия использования')):
            self.assertContains(self.client.get(url), title)
        for page in ('/', '/accounts/signup/'):
            html = self.client.get(page).content.decode()
            self.assertIn('/privacy/', html, page)
            self.assertIn('/terms/', html, page)

    def test_player_sees_privacy_notice_before_joining(self):
        host = User.objects.create_user('notice-host', password='x')
        session = GameSession.objects.create(quiz=Quiz.objects.create(title='Q', author=host), host=host)
        response = self.client.get(f'/join/{session.join_code}/')
        self.assertContains(response, 'href="/privacy/"')
        self.assertContains(response, 'соглашаетесь на обработку')

    @override_settings(PUBLIC_BASE_URL='https://sofa.example')
    def test_robots_and_sitemap(self):
        robots = self.client.get('/robots.txt')
        self.assertEqual(robots['Content-Type'], 'text/plain; charset=utf-8')
        self.assertContains(robots, 'Sitemap: https://sofa.example/sitemap.xml')
        self.assertContains(robots, 'Disallow: /')
        self.assertContains(self.client.get('/sitemap.xml'), '<loc>https://sofa.example/</loc>')

    def test_private_pages_are_not_indexed_but_home_is(self):
        self.assertNotContains(self.client.get('/'), 'noindex')
        self.assertContains(self.client.get('/accounts/login/'), 'noindex')

    def test_deploy_files_exist(self):
        root = Path(settings.BASE_DIR)
        for name in ('Dockerfile', 'docker-compose.yml', '.dockerignore', '.env.production.example',
                     'deploy/entrypoint.sh', 'deploy/healthcheck.py',
                     'deploy/nginx/templates/default.conf.template',
                     'deploy/nginx/templates/sofa-proxy.inc.template'):
            self.assertTrue((root / name).is_file(), name)
        nginx = (root / 'deploy/nginx/templates/default.conf.template').read_text(encoding='utf-8')
        self.assertIn('location /ws/', nginx)
        self.assertIn('proxy_set_header Upgrade $http_upgrade', nginx)
        # X-Forwarded-For перезаписывается, иначе клиент подделает IP и обойдёт лимиты.
        self.assertNotIn('$proxy_add_x_forwarded_for', nginx)
        self.assertIn('--proxy-headers', (root / 'Dockerfile').read_text(encoding='utf-8'))


class SiteDesignTests(TestCase):
    """Все страницы сайта (включая админку и страницы ошибок) оформлены в едином стиле."""

    def setUp(self):
        self.host = User.objects.create_user('host', password='x')
        self.other = User.objects.create_user('other', password='x')
        self.admin = User.objects.create_superuser('boss', password='x')
        self.quiz, _, _ = make_quiz(self.host)
        self.session = services.create_session(self.quiz, self.host)

    def test_404_page_is_branded(self):
        response = self.client.get('/no-such-page/')
        self.assertEqual(response.status_code, 404)
        self.assertContains(response, 'Страница не найдена', status_code=404)
        self.assertContains(response, 'game/game.css', status_code=404)

    def test_403_page_for_foreign_host_screen(self):
        self.client.force_login(self.other)
        response = self.client.get(f'/host/{self.session.id}/')
        self.assertContains(response, 'Нет доступа', status_code=403)

    def test_csrf_failure_page_is_branded(self):
        from django.test import Client
        response = Client(enforce_csrf_checks=True).post('/api/sessions/', {'quiz_id': self.quiz.id})
        self.assertContains(response, 'Запрос не прошёл проверку', status_code=403)

    def test_500_and_400_pages_render_standalone(self):
        from django.test import RequestFactory
        from django.views import defaults
        request = RequestFactory().get('/')
        server_error = defaults.server_error(request)
        self.assertEqual(server_error.status_code, 500)
        self.assertIn('Что-то пошло не так', server_error.content.decode())
        self.assertIn('game/game.css', server_error.content.decode())
        bad_request = defaults.bad_request(request, Exception())
        self.assertEqual(bad_request.status_code, 400)
        self.assertIn('Некорректный запрос', bad_request.content.decode())

    def test_admin_login_uses_site_theme(self):
        response = self.client.get('/admin/login/')
        self.assertContains(response, 'sofa/admin.css')
        self.assertContains(response, 'Sofa')
        self.assertContains(response, 'управление')

    def test_admin_theme_comes_after_login_css(self):
        # login.css подключается позже других стилей админки; тема должна идти после него.
        html = self.client.get('/admin/login/').content.decode()
        self.assertLess(html.index('admin/css/login.css'), html.index('sofa/admin.css'))

    def test_admin_pages_render_with_theme_and_back_link(self):
        self.client.force_login(self.admin)
        index = self.client.get('/admin/')
        self.assertContains(index, 'sofa/admin.css')
        self.assertContains(index, 'К играм')
        self.assertContains(index, '/quizzes/')
        for url in (
            '/admin/quizzes/quiz/',
            f'/admin/quizzes/quiz/{self.quiz.id}/change/',
            '/admin/quizzes/quiz/add/',
            f'/admin/quizzes/round/{self.quiz.rounds.first().id}/change/',
            '/admin/quizzes/question/',
            '/admin/game/gamesession/',
            f'/admin/game/gamesession/{self.session.id}/change/',
            '/admin/game/player/',
        ):
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_admin_uses_russian_section_and_field_names(self):
        self.client.force_login(self.admin)
        index = self.client.get('/admin/').content.decode()
        self.assertIn('Игра', index)
        self.assertIn('Квизы', index)
        listing = self.client.get('/admin/game/gamesession/').content.decode()
        self.assertIn('Код комнаты', listing)

    def test_every_page_of_the_site_extends_base_layout(self):
        templates = Path(settings.BASE_DIR, 'templates')
        pages = [p for p in templates.rglob('*.html') if p.name not in ('base.html', '500.html')
                 and 'partials' not in p.parts]
        self.assertGreaterEqual(len(pages), 10)
        for page in pages:
            text = page.read_text(encoding='utf-8')
            self.assertTrue(
                "{% extends 'base.html' %}" in text or '{% extends "admin/base.html" %}' in text,
                f'{page.name} не использует общий макет',
            )


class StaticSafetyTests(SimpleTestCase):
    def test_brand_assets_exist(self):
        for name in ('logo-dark.png', 'logo-light.png', 'favicon.svg'):
            self.assertTrue(Path(settings.BASE_DIR, 'static', 'brand', name).is_file(), name)
        css = Path(settings.BASE_DIR, 'static', 'game', 'game.css').read_text(encoding='utf-8')
        self.assertIn('#011a43', css)   # фирменный тёмно-синий
        self.assertIn('#e7f40e', css)   # фирменный лайм

    def test_scripts_never_build_markup_from_strings(self):
        scripts = list(Path(settings.BASE_DIR, 'static', 'game').glob('*.js'))
        self.assertGreaterEqual(len(scripts), 4)
        for path in scripts:
            text = path.read_text(encoding='utf-8')
            for forbidden in ('innerHTML', 'outerHTML', 'insertAdjacentHTML', 'document.write', 'eval('):
                self.assertNotIn(forbidden, text, f'{path.name}: {forbidden}')


class SettingsHelpersTests(SimpleTestCase):
    def test_database_url_is_parsed(self):
        from myproject.settings import _database_from_url
        config = _database_from_url('postgres://quiz:p%40ss@db.example:6543/sofa')
        self.assertEqual(config['ENGINE'], 'django.db.backends.postgresql')
        self.assertEqual(
            (config['NAME'], config['USER'], config['PASSWORD'], config['HOST'], config['PORT']),
            ('sofa', 'quiz', 'p@ss', 'db.example', '6543'),
        )

    def test_database_url_rejects_other_schemes(self):
        from django.core.exceptions import ImproperlyConfigured
        from myproject.settings import _database_from_url
        with self.assertRaises(ImproperlyConfigured):
            _database_from_url('mysql://u:p@h/db')

    def test_dotenv_does_not_override_real_environment(self):
        import os
        import tempfile
        from unittest import mock
        from myproject.settings import _load_dotenv

        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / '.env'
            env_file.write_text(
                '# комментарий\nSOFA_A=from_file\nSOFA_B="quoted value"\n\nбез_равно\n',
                encoding='utf-8',
            )
            with mock.patch.dict(os.environ, {'SOFA_A': 'from_env'}, clear=False):
                _load_dotenv(env_file)
                self.assertEqual(os.environ['SOFA_A'], 'from_env')        # окружение главнее файла
                self.assertEqual(os.environ['SOFA_B'], 'quoted value')    # кавычки сняты
            os.environ.pop('SOFA_B', None)


class OriginPolicyTests(SimpleTestCase):
    def test_origin_must_match_host(self):
        from .security import origin_matches_host
        self.assertTrue(origin_matches_host({b'origin': b'http://192.168.0.10:8000', b'host': b'192.168.0.10:8000'}))
        self.assertTrue(origin_matches_host({b'origin': b'HTTP://Quiz.Example', b'host': b'quiz.example'}))
        self.assertFalse(origin_matches_host({b'origin': b'http://evil.example', b'host': b'192.168.0.10:8000'}))
        self.assertFalse(origin_matches_host({b'origin': b'http://192.168.0.10:9999', b'host': b'192.168.0.10:8000'}))
        self.assertFalse(origin_matches_host({b'origin': b'http://a.example'}))  # Origin есть, а Host нет
        self.assertFalse(origin_matches_host({b'origin': b'null', b'host': b'a.example'}))
        self.assertTrue(origin_matches_host({b'host': b'a.example'}))  # не браузер: Origin нет


class RealApplicationTests(TransactionTestCase):
    """Через настоящее ASGI-приложение: маршруты, проверка Origin и вход ведущего по cookie сессии."""

    def setUp(self):
        self.host = User.objects.create_user('host', password='x')
        self.quiz, _, _ = make_quiz(self.host)
        self.session = services.create_session(self.quiz, self.host)
        self.client.force_login(self.host)
        self.cookie = f"sessionid={self.client.cookies['sessionid'].value}".encode()

    def _app(self):
        from myproject.asgi import application
        return application

    async def test_screen_route_works_through_full_stack(self):
        code = self.session.join_code
        comm = WebsocketCommunicator(
            self._app(), f'/ws/screen/{code}/',
            headers=[(b'host', b'testserver'), (b'origin', b'http://testserver')],
        )
        connected, _ = await comm.connect()
        self.assertTrue(connected)
        self.assertEqual((await comm.receive_json_from())['join_code'], code)
        await comm.disconnect()

    async def test_dev_mode_rejects_pages_from_other_hosts(self):
        # В режиме разработки ALLOWED_HOSTS = ['*'], и проверка Origin не должна пускать чужие сайты.
        code = self.session.join_code
        comm = WebsocketCommunicator(
            self._app(), f'/ws/screen/{code}/',
            headers=[(b'host', b'testserver'), (b'origin', b'http://evil.example')],
        )
        connected, _ = await comm.connect()
        self.assertFalse(connected)

    async def test_host_is_authenticated_by_session_cookie(self):
        path = f'/ws/host/{self.session.id}/'
        comm = WebsocketCommunicator(
            self._app(), path,
            headers=[(b'host', b'testserver'), (b'origin', b'http://testserver'), (b'cookie', self.cookie)],
        )
        connected, _ = await comm.connect()
        self.assertTrue(connected)
        state = await comm.receive_json_from()
        self.assertIn('host', state)
        await comm.disconnect()

        # Без cookie тот же адрес закрывается кодом «нет доступа».
        anonymous = WebsocketCommunicator(
            self._app(), path, headers=[(b'host', b'testserver'), (b'origin', b'http://testserver')],
        )
        await anonymous.connect()
        output = await anonymous.receive_output()
        self.assertEqual(output['code'], consumers.CLOSE_FORBIDDEN)

    @override_settings(ALLOWED_HOSTS=['quiz.example'])
    async def test_foreign_origin_is_rejected(self):
        # Валидатор запоминает ALLOWED_HOSTS при создании, поэтому собираем стек здесь,
        # а не берём myproject.asgi (его нельзя импортировать под подменой настроек).
        from channels.auth import AuthMiddlewareStack
        from channels.routing import URLRouter
        from channels.security.websocket import AllowedHostsOriginValidator
        from .routing import websocket_urlpatterns

        stack = AllowedHostsOriginValidator(AuthMiddlewareStack(URLRouter(websocket_urlpatterns)))
        code = self.session.join_code

        evil = WebsocketCommunicator(stack, f'/ws/screen/{code}/', headers=[(b'origin', b'http://evil.example')])
        connected, _ = await evil.connect()
        self.assertFalse(connected)

        friendly = WebsocketCommunicator(stack, f'/ws/screen/{code}/', headers=[(b'origin', b'http://quiz.example')])
        connected, _ = await friendly.connect()
        self.assertTrue(connected)
        await friendly.disconnect()


def _comm(consumer, user, kwargs, path):
    return WebsocketCommunicator(_as_user(consumer.as_asgi(), user, kwargs), path)


async def _collect(comm, timeout=0.3):
    """Забирает все сообщения, пришедшие подряд."""
    messages = []
    # receive_nothing не отменяет приложение при таймауте (в отличие от receive_json_from).
    while not await comm.receive_nothing(timeout=timeout, interval=0.01):
        messages.append(await comm.receive_json_from())
    return messages


class WebSocketHardeningTests(TransactionTestCase):
    def setUp(self):
        self.host = User.objects.create_user('host', password='x')
        self.quiz, self.q_buzz, self.q_text = make_quiz(self.host)
        self.session = services.create_session(self.quiz, self.host)
        self.code = self.session.join_code
        self.sid = self.session.id

    def _host(self):
        return _comm(consumers.HostConsumer, self.host, {'session_id': self.sid}, f'/ws/host/{self.sid}/')

    def _player(self):
        return _comm(consumers.PlayerConsumer, AnonymousUser(), {'join_code': self.code}, f'/ws/play/{self.code}/')

    def _screen(self):
        return _comm(consumers.ScreenConsumer, AnonymousUser(), {'join_code': self.code}, f'/ws/screen/{self.code}/')

    async def test_unknown_room_code_is_closed_with_not_found(self):
        comm = _comm(consumers.PlayerConsumer, AnonymousUser(), {'join_code': 'ZZZZZ'}, '/ws/play/ZZZZZ/')
        await comm.connect()
        output = await comm.receive_output()
        self.assertEqual(output['type'], 'websocket.close')
        self.assertEqual(output['code'], consumers.CLOSE_NOT_FOUND)

    async def test_screen_gets_public_state_and_cannot_act(self):
        screen = self._screen()
        connected, _ = await screen.connect()
        self.assertTrue(connected)
        state = await screen.receive_json_from()
        self.assertEqual(state['type'], 'state')
        self.assertNotIn('host', state)  # ответы игроков и пульт ведущего экрану зала не приходят

        await screen.send_json_to({'action': 'buzz'})
        error = await _receive_type(screen, 'error')
        self.assertEqual(error['message'], 'Неизвестное действие')
        await screen.send_json_to({'action': 'start_game'})
        error = await _receive_type(screen, 'error')
        self.assertEqual(error['message'], 'Неизвестное действие')
        await screen.disconnect()

    async def test_old_socket_closing_keeps_player_online(self):
        first, second = self._player(), self._player()
        for comm in (first, second):
            await comm.connect()
            await _receive_type(comm, 'state')

        await first.send_json_to({'action': 'join', 'nickname': 'Аня'})
        joined = await _receive_type(first, 'joined')

        # Телефон открыл новое соединение, пока старое ещё не закрыто.
        await second.send_json_to({'action': 'join', 'nickname': 'Аня', 'token': joined['token']})
        await _receive_type(second, 'joined')

        await first.disconnect()  # закрылось старое соединение
        player = await database_sync_to_async(Player.objects.get)(pk=joined['player_id'])
        self.assertTrue(player.is_connected)

        await second.disconnect()  # закрылось текущее
        player = await database_sync_to_async(Player.objects.get)(pk=joined['player_id'])
        self.assertFalse(player.is_connected)

    @override_settings(GAME_WS_BURST=3, GAME_WS_RATE=0.001)
    async def test_message_flood_is_throttled(self):
        screen = self._screen()
        await screen.connect()
        await _receive_type(screen, 'state')
        for _ in range(12):
            await screen.send_json_to({'action': 'resume'})
        answered = [m for m in await _collect(screen) if m.get('type') == 'state']
        self.assertEqual(len(answered), 3)  # остальные 9 отброшены
        await screen.disconnect()

    async def test_oversized_message_is_rejected(self):
        screen = self._screen()
        await screen.connect()
        await _receive_type(screen, 'state')
        await screen.send_to(text_data='x' * 5000)
        error = await _receive_type(screen, 'error')
        self.assertEqual(error['message'], 'Сообщение слишком длинное')
        await screen.disconnect()

    async def test_deleted_game_closes_socket_with_not_found(self):
        host = self._host()
        await host.connect()
        await host.receive_json_from()
        await database_sync_to_async(GameSession.objects.filter(pk=self.sid).delete)()

        await host.send_json_to({'action': 'resume'})
        error = await _receive_type(host, 'error')
        self.assertEqual(error['message'], 'Игра не найдена')
        output = await host.receive_output()
        self.assertEqual(output['type'], 'websocket.close')
        self.assertEqual(output['code'], consumers.CLOSE_NOT_FOUND)

    async def test_kick_notifies_the_player(self):
        host, player = self._host(), self._player()
        await host.connect()
        await host.receive_json_from()
        await player.connect()
        await _receive_type(player, 'state')
        await player.send_json_to({'action': 'join', 'nickname': 'Аня'})
        joined = await _receive_type(player, 'joined')

        await host.send_json_to({'action': 'kick_player', 'player_id': joined['player_id']})
        await _receive_type(player, 'kicked')
        exists = await database_sync_to_async(Player.objects.filter(pk=joined['player_id']).exists)()
        self.assertFalse(exists)
        await host.disconnect()

    async def test_finish_game_reaches_players_and_blocks_actions(self):
        host, player = self._host(), self._player()
        await host.connect()
        await host.receive_json_from()
        await player.connect()
        await _receive_type(player, 'state')
        await player.send_json_to({'action': 'join', 'nickname': 'Аня'})
        await _receive_type(player, 'joined')

        await host.send_json_to({'action': 'start_game'})
        await _receive_state(player, status='running')
        await host.send_json_to({'action': 'finish_game'})
        await _receive_state(player, status='finished')

        await host.send_json_to({'action': 'open_question'})
        error = await _receive_type(host, 'error')
        self.assertEqual(error['message'], 'Игра уже завершена')
        await player.disconnect()
        await host.disconnect()

    async def test_host_reconnect_restores_lost_timer(self):
        # Сервер перезапустили во время вопроса: дедлайн уже прошёл, таймера в памяти нет.
        def prepare():
            services.start_game(self.sid)
            services.open_question(self.sid)
            GameSession.objects.filter(pk=self.sid).update(deadline=timezone.now() - timedelta(seconds=1))

        await database_sync_to_async(prepare)()
        consumers.cancel_expiry(self.sid)

        host = self._host()
        await host.connect()
        first = await host.receive_json_from()
        self.assertEqual(first['phase'], 'open')
        revealed = await _receive_state(host, phase='revealed')
        self.assertEqual(revealed['reveal']['correct_answer'], 'Ответ 1')

        consumers.cancel_expiry(self.sid)
        await host.disconnect()
