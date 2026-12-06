import asyncio

from channels.db import database_sync_to_async
from channels.testing import WebsocketCommunicator
from django.contrib.auth.models import AnonymousUser, User
from django.test import TestCase, TransactionTestCase

from quizzes.models import Question, Quiz, Round

from . import consumers, services
from .models import Answer, Buzz, GameSession, Player
from .services import GameError


def make_quiz(author):
    """Квиз: раунд «кнопка» (1 вопрос) и раунд «текст» (1 вопрос)."""
    quiz = Quiz.objects.create(title='Новогодний квиз', author=author)
    buzz_round = Round.objects.create(
        quiz=quiz, order=1, round_type='buzzer', title='Кнопка', points=100, time_limit=30,
    )
    q_buzz = Question.objects.create(round=buzz_round, order=1, text='Вопрос на кнопку', correct_answer='Ответ 1')
    text_round = Round.objects.create(
        quiz=quiz, order=2, round_type='sync', title='Текст', points=50, time_limit=30,
    )
    q_text = Question.objects.create(
        round=text_round,
        order=1,
        text='Какое дерево ставят на Новый год?',
        correct_answer='Ёлка',
        acceptable_answers=['новогодняя ёлка'],
    )
    return quiz, q_buzz, q_text


class ServiceTests(TestCase):
    def setUp(self):
        self.host = User.objects.create_user('host', password='x')
        self.quiz, self.q_buzz, self.q_text = make_quiz(self.host)
        self.session = services.create_session(self.quiz, self.host)
        self.anya, _ = services.join_player(self.session.id, 'Аня')
        self.boris, _ = services.join_player(self.session.id, 'Борис')
        services.start_game(self.session.id)

    def test_join_code_is_generated(self):
        self.assertEqual(len(self.session.join_code), 5)
        self.assertEqual(services.session_id_by_code(self.session.join_code.lower()), self.session.id)

    def test_duplicate_nickname_rejected(self):
        with self.assertRaises(GameError):
            services.join_player(self.session.id, 'Аня')

    def test_reconnect_with_token_keeps_player_and_score(self):
        self.anya.score = 300
        self.anya.save()
        player, reconnected = services.join_player(self.session.id, 'Другой ник', token=str(self.anya.token))
        self.assertTrue(reconnected)
        self.assertEqual(player.id, self.anya.id)
        self.assertEqual(player.score, 300)

    def test_cannot_join_finished_game(self):
        services.finish_game(self.session.id)
        with self.assertRaises(GameError):
            services.join_player(self.session.id, 'Поздний')

    def test_open_question_moves_through_quiz_in_order(self):
        session, question = services.open_question(self.session.id)
        self.assertEqual(question.id, self.q_buzz.id)
        self.assertEqual(session.phase, 'open')
        self.assertEqual(session.question_number, 1)
        self.assertGreater(session.deadline, session.started_at)

        with self.assertRaises(GameError):
            services.open_question(self.session.id)  # предыдущий вопрос ещё открыт

        services.reveal_question(self.session.id)
        _, question = services.open_question(self.session.id)
        self.assertEqual(question.id, self.q_text.id)

        services.reveal_question(self.session.id)
        with self.assertRaises(GameError):
            services.open_question(self.session.id)  # вопросы закончились

    def test_first_buzz_wins_and_second_is_ignored(self):
        services.open_question(self.session.id)
        first = services.press_buzzer(self.session.id, self.anya.id)
        second = services.press_buzzer(self.session.id, self.boris.id)
        self.assertIsNotNone(first)
        self.assertIsNone(second)
        self.assertEqual(Buzz.objects.filter(session=self.session).count(), 1)
        self.session.refresh_from_db()
        self.assertEqual(self.session.phase, 'locked')

    def test_buzz_is_refused_before_question_opens(self):
        with self.assertRaises(GameError):
            services.press_buzzer(self.session.id, self.anya.id)

    def test_correct_buzz_awards_points_and_reveals(self):
        services.open_question(self.session.id)
        services.press_buzzer(self.session.id, self.anya.id)
        services.judge_buzz(self.session.id, correct=True)
        self.anya.refresh_from_db()
        self.session.refresh_from_db()
        self.assertEqual(self.anya.score, 100)
        self.assertEqual(self.session.phase, 'revealed')

    def test_wrong_buzz_reopens_for_others_but_not_for_same_player(self):
        services.open_question(self.session.id)
        services.press_buzzer(self.session.id, self.anya.id)
        services.judge_buzz(self.session.id, correct=False)
        self.session.refresh_from_db()
        self.assertEqual(self.session.phase, 'open')

        self.assertIsNone(services.press_buzzer(self.session.id, self.anya.id))
        self.assertIsNotNone(services.press_buzzer(self.session.id, self.boris.id))

    def test_buzz_round_refuses_text_answers(self):
        services.open_question(self.session.id)
        with self.assertRaises(GameError):
            services.submit_answer(self.session.id, self.anya.id, 'ёлка')

    def test_text_answers_are_judged_on_reveal(self):
        services.open_question(self.session.id)
        services.reveal_question(self.session.id)
        services.open_question(self.session.id)  # текстовый вопрос

        services.submit_answer(self.session.id, self.anya.id, 'Новогодняя ёлка')
        services.submit_answer(self.session.id, self.boris.id, 'сосна')
        services.submit_answer(self.session.id, self.anya.id, 'Ёлка!')  # перезапись своего ответа

        services.reveal_question(self.session.id)
        self.anya.refresh_from_db()
        self.boris.refresh_from_db()
        self.assertEqual(self.anya.score, 50)
        self.assertEqual(self.boris.score, 0)
        self.assertEqual(Answer.objects.filter(session=self.session).count(), 2)

    def test_manual_judge_recalculates_points(self):
        services.open_question(self.session.id)
        services.reveal_question(self.session.id)
        services.open_question(self.session.id)
        answer = services.submit_answer(self.session.id, self.boris.id, 'сосна')
        services.reveal_question(self.session.id)  # автопроверка: неверно

        services.judge_answer(self.session.id, answer.id, correct=True)  # ведущий засчитал
        self.boris.refresh_from_db()
        self.assertEqual(self.boris.score, 50)

        services.judge_answer(self.session.id, answer.id, correct=False)
        self.boris.refresh_from_db()
        self.assertEqual(self.boris.score, 0)

    def test_stale_timer_does_not_close_next_question(self):
        services.open_question(self.session.id)
        services.reveal_question(self.session.id)
        services.open_question(self.session.id)
        # Таймер от предыдущего вопроса срабатывает уже после смены вопроса.
        self.assertIsNone(services.reveal_question(self.session.id, question_id=self.q_buzz.id))
        self.session.refresh_from_db()
        self.assertEqual(self.session.phase, 'open')

    def test_timer_does_not_close_question_waiting_for_host(self):
        services.open_question(self.session.id)
        services.press_buzzer(self.session.id, self.anya.id)
        self.assertIsNone(services.reveal_question(self.session.id, question_id=self.q_buzz.id))

    def test_host_reveal_without_open_question_is_error(self):
        with self.assertRaises(GameError):
            services.reveal_question(self.session.id)

    def test_state_hides_correct_answer_until_reveal(self):
        services.open_question(self.session.id)
        state = services.build_state(self.session.id)
        self.assertEqual(state['question']['text'], 'Вопрос на кнопку')
        self.assertIsNone(state['reveal'])
        self.assertNotIn('Ответ 1', str(state))

        services.press_buzzer(self.session.id, self.anya.id)
        services.judge_buzz(self.session.id, correct=True)
        state = services.build_state(self.session.id)
        self.assertEqual(state['reveal']['correct_answer'], 'Ответ 1')

    def test_host_state_contains_answers_and_pending_buzz(self):
        services.open_question(self.session.id)
        buzz = services.press_buzzer(self.session.id, self.anya.id)
        state = services.build_state(self.session.id, host=True)
        self.assertEqual(state['host']['pending_buzz_id'], buzz.id)
        self.assertEqual(state['locked_by']['nickname'], 'Аня')

    def test_kick_removes_player(self):
        services.kick_player(self.session.id, self.boris.id)
        self.assertFalse(Player.objects.filter(pk=self.boris.id).exists())
        with self.assertRaises(GameError):
            services.kick_player(self.session.id, self.boris.id)

    def test_finished_game_rejects_actions(self):
        services.finish_game(self.session.id)
        with self.assertRaises(GameError):
            services.open_question(self.session.id)
        with self.assertRaises(GameError):
            services.finish_game(self.session.id)

    def test_start_twice_is_error(self):
        with self.assertRaises(GameError):
            services.start_game(self.session.id)


class ViewTests(TestCase):
    def setUp(self):
        self.host = User.objects.create_user('host', password='x')
        self.other = User.objects.create_user('other', password='x')
        self.quiz, _, _ = make_quiz(self.host)
        self.session = services.create_session(self.quiz, self.host)

    def test_quiz_list_requires_login(self):
        response = self.client.get('/quizzes/')
        self.assertEqual(response.status_code, 302)

    def test_host_creates_session_and_is_redirected(self):
        self.client.force_login(self.host)
        response = self.client.post('/api/sessions/', {'quiz_id': self.quiz.id})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(GameSession.objects.filter(quiz=self.quiz).count(), 2)

    def test_create_session_rejects_get_and_foreign_private_quiz(self):
        self.client.force_login(self.other)
        self.assertEqual(self.client.get('/api/sessions/?quiz_id=%d' % self.quiz.id).status_code, 405)
        self.assertEqual(self.client.post('/api/sessions/', {'quiz_id': self.quiz.id}).status_code, 404)

    def test_host_screen_only_for_owner(self):
        url = f'/host/{self.session.id}/'
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.host)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.session.join_code)

    def test_player_page_uses_join_code_not_session_id(self):
        response = self.client.get(f'/join/{self.session.join_code.lower()}/')
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, str(self.session.id))


def _as_user(app, user, url_kwargs):
    """Оборачивает консьюмер: подставляет пользователя и параметры маршрута."""
    async def wrapped(scope, receive, send):
        scope = dict(scope, user=user, url_route={'args': (), 'kwargs': url_kwargs})
        return await app(scope, receive, send)
    return wrapped


async def _receive_type(comm, msg_type, timeout=2):
    while True:
        message = await comm.receive_json_from(timeout=timeout)
        if message.get('type') == msg_type:
            return message


async def _receive_state(comm, timeout=2, **expected):
    """Читает состояния, пока не придёт нужное (старые сообщения из очереди пропускаются)."""
    while True:
        message = await _receive_type(comm, 'state', timeout=timeout)
        if all(message.get(key) == value for key, value in expected.items()):
            return message


class WebSocketFlowTests(TransactionTestCase):
    def setUp(self):
        self.host = User.objects.create_user('host', password='x')
        self.quiz, self.q_buzz, self.q_text = make_quiz(self.host)
        self.session = services.create_session(self.quiz, self.host)

    async def test_non_owner_cannot_open_host_socket(self):
        other = await database_sync_to_async(User.objects.create_user)('stranger', password='x')
        app = _as_user(consumers.HostConsumer.as_asgi(), other, {'session_id': self.session.id})
        comm = WebsocketCommunicator(app, f'/ws/host/{self.session.id}/')
        await comm.connect()
        # Соединение принимается и сразу закрывается кодом 4403, который увидит браузер.
        output = await comm.receive_output()
        self.assertEqual(output['type'], 'websocket.close')
        self.assertEqual(output['code'], consumers.CLOSE_FORBIDDEN)

    async def test_full_buzzer_round_over_websocket(self):
        sid = self.session.id
        code = self.session.join_code

        host = WebsocketCommunicator(
            _as_user(consumers.HostConsumer.as_asgi(), self.host, {'session_id': sid}),
            f'/ws/host/{sid}/',
        )
        connected, _ = await host.connect()
        self.assertTrue(connected)
        self.assertEqual((await host.receive_json_from())['status'], 'lobby')

        anya = WebsocketCommunicator(
            _as_user(consumers.PlayerConsumer.as_asgi(), AnonymousUser(), {'join_code': code}),
            f'/ws/play/{code}/',
        )
        boris = WebsocketCommunicator(
            _as_user(consumers.PlayerConsumer.as_asgi(), AnonymousUser(), {'join_code': code}),
            f'/ws/play/{code}/',
        )
        for comm in (anya, boris):
            connected, _ = await comm.connect()
            self.assertTrue(connected)
            await _receive_type(comm, 'state')

        await anya.send_json_to({'action': 'join', 'nickname': 'Аня'})
        joined = await _receive_type(anya, 'joined')
        self.assertEqual(joined['nickname'], 'Аня')
        await _receive_type(host, 'state')

        await boris.send_json_to({'action': 'join', 'nickname': 'Борис'})
        await _receive_type(boris, 'joined')
        host_state = await _receive_type(host, 'state')
        self.assertEqual(len(host_state['players']), 2)

        await host.send_json_to({'action': 'start_game'})
        await _receive_state(anya, status='running')

        await host.send_json_to({'action': 'open_question'})
        opened = await _receive_state(anya, phase='open')
        self.assertEqual(opened['question']['round_type'], 'buzzer')

        await anya.send_json_to({'action': 'buzz'})
        locked = await _receive_state(host, phase='locked')
        self.assertEqual(locked['locked_by']['nickname'], 'Аня')

        # Борис нажимает позже: ведущий ничего нового не получает.
        await boris.send_json_to({'action': 'buzz'})
        self.assertTrue(await host.receive_nothing(timeout=0.5))

        await host.send_json_to({'action': 'judge_buzz', 'correct': True})
        judged = await _receive_state(anya, phase='revealed')
        self.assertEqual(judged['reveal']['correct_answer'], 'Ответ 1')

        # Закрываем таймер, чтобы он не остался висеть после теста.
        consumers.cancel_expiry(sid)
        for comm in (anya, boris, host):
            await comm.disconnect()

    async def test_player_cannot_judge(self):
        sid = self.session.id
        code = self.session.join_code
        player = WebsocketCommunicator(
            _as_user(consumers.PlayerConsumer.as_asgi(), AnonymousUser(), {'join_code': code}),
            f'/ws/play/{code}/',
        )
        await player.connect()
        await _receive_type(player, 'state')
        await player.send_json_to({'action': 'judge_buzz', 'correct': True})
        # У игрока нет обработчика действий ведущего, поэтому действие отклоняется.
        message = await _receive_type(player, 'error')
        self.assertEqual(message['message'], 'Неизвестное действие')
        await player.disconnect()
