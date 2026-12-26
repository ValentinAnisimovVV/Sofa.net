"""«Своя игра» (табло) и «Правда или миф» (флажки)."""
from channels.testing import WebsocketCommunicator
from django.contrib.auth.models import AnonymousUser, User
from django.test import TestCase, TransactionTestCase

from quizzes.models import Question, Quiz, Round

from . import consumers, services
from .models import GameSession
from .services import GameError
from .tests import _as_user, _receive_state, _receive_type


def make_quiz(author):
    quiz = Quiz.objects.create(title='Квиз', author=author)
    board = Round.objects.create(quiz=quiz, order=1, round_type='board', title='Своя игра', time_limit=30,
                                 wrong_penalty=True)
    cells = {}
    order = 0
    for category in ('Мемы', 'Футбол'):
        for price in (200, 400):
            order += 1
            cells[(category, price)] = Question.objects.create(
                round=board, order=order, category=category, points=price,
                text=f'{category} {price}?', correct_answer='ответ',
            )
    tf = Round.objects.create(quiz=quiz, order=2, round_type='truefalse', title='Правда или миф',
                              points=100, time_limit=30)
    tf_q = Question.objects.create(round=tf, order=1, text='Бананы радиоактивны', correct_answer='Правда')
    return quiz, cells, tf_q


class BoardRoundTests(TestCase):
    def setUp(self):
        self.host = User.objects.create_user('host', password='x')
        self.quiz, self.cells, self.tf_q = make_quiz(self.host)
        self.assertEqual(self.quiz.validation_problems(), [])
        self.session = services.create_session(self.quiz, self.host)
        self.anya, _ = services.join_player(self.session.id, 'Аня')
        self.boris, _ = services.join_player(self.session.id, 'Борис')
        services.start_game(self.session.id)
        self.sid = self.session.id

    def test_board_columns_follow_prices(self):
        """У темы без вопроса за 200 клетка 400 стоит во втором столбце, как в редакторе."""
        self.cells[('Мемы', 200)].delete()
        services.open_question(self.sid)
        board = services.build_state(self.sid)['board']
        memes, football = board['categories']
        self.assertIsNone(memes['cells'][0])
        self.assertEqual(memes['cells'][1]['points'], 400)
        self.assertEqual([c['points'] for c in football['cells']], [200, 400])
        self.assertEqual(board['columns'], 2)
        self.assertEqual(board['left'], 3)

    def test_board_phase_and_state(self):
        session, question = services.open_question(self.sid)
        self.assertIsNone(question)
        self.assertEqual(session.phase, 'board')
        state = services.build_state(self.sid)
        board = state['board']
        self.assertEqual([c['name'] for c in board['categories']], ['Мемы', 'Футбол'])
        self.assertEqual([cell['points'] for cell in board['categories'][0]['cells']], [200, 400])
        self.assertEqual(board['left'], 4)
        self.assertEqual(board['chooser']['nickname'], 'Аня')   # отстающий (при равенстве — кто раньше вошёл)
        self.assertNotIn('ответ', str(board))

        with self.assertRaises(GameError):
            services.open_question(self.sid)   # на табло «дальше» не работает — надо выбрать клетку

    def test_only_chooser_or_host_picks(self):
        services.open_question(self.sid)
        q = self.cells[('Футбол', 400)]
        with self.assertRaises(GameError):
            services.pick_question(self.sid, q.id, player_id=self.boris.id)
        session, picked = services.pick_question(self.sid, q.id, player_id=self.anya.id)
        self.assertEqual(picked.id, q.id)
        self.assertEqual(session.phase, 'open')
        state = services.build_state(self.sid)
        self.assertEqual(state['question']['category'], 'Футбол')
        self.assertEqual(state['question']['points'], 400)

    def test_wrong_answer_costs_price_and_right_answer_passes_turn(self):
        services.open_question(self.sid)
        q = self.cells[('Мемы', 400)]
        services.pick_question(self.sid, q.id)   # ведущий
        services.press_buzzer(self.sid, self.anya.id)
        services.judge_buzz(self.sid, correct=False)
        services.press_buzzer(self.sid, self.boris.id)
        services.judge_buzz(self.sid, correct=True)
        self.anya.refresh_from_db()
        self.boris.refresh_from_db()
        self.assertEqual(self.anya.score, -400)
        self.assertEqual(self.boris.score, 400)

        session, question = services.open_question(self.sid)   # обратно на табло
        self.assertIsNone(question)
        self.assertEqual(session.chooser_id, self.boris.id)
        state = services.build_state(self.sid)
        played = [c for cat in state['board']['categories'] for c in cat['cells'] if c['played']]
        self.assertEqual([c['id'] for c in played], [q.id])
        with self.assertRaises(GameError):
            services.pick_question(self.sid, q.id, player_id=self.boris.id)   # уже сыграно

    def test_penalty_can_be_turned_off(self):
        Round.objects.filter(round_type='board').update(wrong_penalty=False)
        services.open_question(self.sid)
        q = self.cells[('Мемы', 400)]
        services.pick_question(self.sid, q.id)
        self.assertFalse(services.build_state(self.sid)['question']['penalty'])
        services.press_buzzer(self.sid, self.anya.id)
        services.judge_buzz(self.sid, correct=False)
        self.anya.refresh_from_db()
        self.assertEqual(self.anya.score, 0)

    def test_penalty_in_plain_buzzer_round(self):
        Round.objects.filter(round_type='board').update(round_type='buzzer')
        services.open_question(self.sid)   # обычная «кнопка», штраф включён
        services.press_buzzer(self.sid, self.anya.id)
        services.judge_buzz(self.sid, correct=False)
        self.anya.refresh_from_db()
        self.assertEqual(self.anya.score, -200)

    def test_all_wrong_closes_question(self):
        services.open_question(self.sid)
        services.pick_question(self.sid, self.cells[('Мемы', 200)].id)
        for player in (self.anya, self.boris):
            services.press_buzzer(self.sid, player.id)
            services.judge_buzz(self.sid, correct=False)
        self.assertEqual(GameSession.objects.get(pk=self.sid).phase, 'revealed')

    def test_board_finishes_then_next_round(self):
        services.open_question(self.sid)
        for q in self.cells.values():
            services.pick_question(self.sid, q.id)
            services.reveal_question(self.sid)
            session, question = services.open_question(self.sid)
        self.assertEqual(question.id, self.tf_q.id)

    def test_skip_round(self):
        services.open_question(self.sid)
        services.skip_round(self.sid)
        _, question = services.open_question(self.sid)
        self.assertEqual(question.id, self.tf_q.id)


class TrueFalseTests(TestCase):
    def setUp(self):
        self.host = User.objects.create_user('host', password='x')
        quiz, _, self.tf_q = make_quiz(self.host)
        quiz.rounds.filter(round_type='board').delete()
        self.session = services.create_session(quiz, self.host)
        self.sid = self.session.id
        self.players = [services.join_player(self.sid, name)[0] for name in ('Аня', 'Борис', 'Вера', 'Гоша')]
        services.start_game(self.sid)
        services.open_question(self.sid)

    def test_flags_and_confidence(self):
        anya, boris, vera, gosha = self.players
        services.submit_answer(self.sid, anya.id, 'truth')
        services.submit_answer(self.sid, boris.id, 'myth', confident=True)
        services.submit_answer(self.sid, vera.id, 'Правда', confident=True)
        with self.assertRaises(GameError):
            services.submit_answer(self.sid, gosha.id, 'не знаю')

        state = services.build_state(self.sid)
        self.assertEqual(len(state['answered_player_ids']), 3)
        self.assertNotIn('Правда', str(state['answered_player_ids']))

        services.reveal_question(self.sid)
        scores = {p.nickname: p.score for p in self.session.players.all()}
        self.assertEqual(scores, {'Аня': 100, 'Борис': -100, 'Вера': 200, 'Гоша': 0})

        reveal = services.build_state(self.sid)['reveal']
        self.assertEqual(reveal['verdict'], 'truth')
        self.assertEqual(reveal['tally'], {'truth': 2, 'myth': 1})
        boris_result = next(r for r in reveal['results'] if r['nickname'] == 'Борис')
        self.assertEqual((boris_result['choice'], boris_result['confident']), ('myth', True))

    def test_explanation_is_shown_only_after_reveal(self):
        self.tf_q.explanation = 'В них есть калий-40'
        self.tf_q.save()
        self.assertNotIn('калий-40', str(services.build_state(self.sid, host=True)))
        services.reveal_question(self.sid)
        self.assertEqual(services.build_state(self.sid)['reveal']['explanation'], 'В них есть калий-40')

    def test_change_mind_until_time_is_up(self):
        anya = self.players[0]
        services.submit_answer(self.sid, anya.id, 'myth', confident=True)
        services.submit_answer(self.sid, anya.id, 'truth', confident=False)
        services.reveal_question(self.sid)
        anya.refresh_from_db()
        self.assertEqual(anya.score, 100)

    def test_everyone_answered_closes_early(self):
        for p in self.players[:-1]:
            services.submit_answer(self.sid, p.id, 'truth')
            self.assertIsNone(services.hurry_if_all_answered(self.sid))
        services.submit_answer(self.sid, self.players[-1].id, 'myth')
        hurry = services.hurry_if_all_answered(self.sid)
        self.assertIsNotNone(hurry)
        self.assertEqual(hurry[0], self.tf_q.id)
        self.assertLessEqual((hurry[1] - GameSession.objects.get(pk=self.sid).started_at).total_seconds(), 60)
        self.assertIsNone(services.hurry_if_all_answered(self.sid))   # второй раз не сдвигаем

    def test_true_false_question_needs_truth_or_myth(self):
        self.tf_q.correct_answer = 'может быть'
        self.tf_q.save()
        problems = self.tf_q.round.quiz.validation_problems()
        self.assertTrue(any('Правда' in p for p in problems))


class WebSocketRoundsTests(TransactionTestCase):
    """Игрок выбирает клетку с телефона, затем поднимает флажок; все ответили — вопрос закрывается."""

    async def test_pick_and_flag_over_websocket(self):
        from channels.db import database_sync_to_async as db

        host_user = await db(User.objects.create_user)('host', password='x')
        quiz, cells, tf_q = await db(make_quiz)(host_user)
        await db(Question.objects.filter(round__round_type='board').exclude(category='Мемы', points=200).delete)()
        session = await db(services.create_session)(quiz, host_user)
        sid, code = session.id, session.join_code
        services.HURRY_SECONDS, saved = 0.3, services.HURRY_SECONDS

        host = WebsocketCommunicator(_as_user(consumers.HostConsumer.as_asgi(), host_user, {'session_id': sid}),
                                     f'/ws/host/{sid}/')
        anya = WebsocketCommunicator(_as_user(consumers.PlayerConsumer.as_asgi(), AnonymousUser(), {'join_code': code}),
                                     f'/ws/play/{code}/')
        try:
            await host.connect()
            await anya.connect()
            await _receive_type(anya, 'state')
            await anya.send_json_to({'action': 'join', 'nickname': 'Аня'})
            await _receive_type(anya, 'joined')
            await host.send_json_to({'action': 'start_game'})
            await host.send_json_to({'action': 'open_question'})
            board = await _receive_state(anya, phase='board')
            cell = board['board']['categories'][0]['cells'][0]
            self.assertEqual(board['board']['chooser']['nickname'], 'Аня')

            await anya.send_json_to({'action': 'pick_question', 'question_id': cell['id']})
            opened = await _receive_state(anya, phase='open')
            self.assertEqual(opened['question']['category'], 'Мемы')

            await host.send_json_to({'action': 'reveal'})
            await _receive_state(anya, phase='revealed')
            await host.send_json_to({'action': 'open_question'})   # табло пустое → следующий раунд
            tf = await _receive_state(anya, phase='open')
            self.assertEqual(tf['question']['round_type'], 'truefalse')

            await anya.send_json_to({'action': 'submit_answer', 'text': 'truth', 'confident': True})
            saved_msg = await _receive_type(anya, 'answer_saved')
            self.assertEqual((saved_msg['text'], saved_msg['confident']), ('Правда', True))
            # Ответили все — вопрос закрывается досрочно, не дожидаясь 30 секунд.
            revealed = await _receive_state(anya, timeout=3, phase='revealed')
            self.assertEqual(revealed['reveal']['verdict'], 'truth')
            self.assertEqual(revealed['players'][0]['score'], 200)
        finally:
            services.HURRY_SECONDS = saved
            consumers.cancel_expiry(sid)
            await anya.disconnect()
            await host.disconnect()
