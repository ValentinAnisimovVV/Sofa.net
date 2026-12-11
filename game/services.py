"""Игровая логика квиза. Все изменения состояния игры идут через эти функции.

Функции, которые меняют данные, выполняются в транзакции и берут блокировку строки
сессии (select_for_update). Условные UPDATE защищают от гонок: два игрока нажали
кнопку одновременно — выиграет только один. Чтение состояния — в модуле `state`.
"""
import uuid
from datetime import timedelta
from typing import Dict, Optional, Tuple

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from quizzes.models import TRUTH_LABELS, Question, Quiz, Round, truth_value

from .constants import Phase, RoundType, Status
from .models import Answer, Buzz, GameSession, Player
from .state import build_state  # noqa: F401  (реэкспорт для обратной совместимости)

MAX_NICKNAME = 30
MAX_ANSWER = 300
# Все в сети ответили — вопрос закроется через столько секунд (успеть передумать).
HURRY_SECONDS = 3


class GameError(Exception):
    """Ошибка, которую можно показать ведущему или игроку."""


def _now():
    return timezone.now()


def _lock(session_id) -> GameSession:
    return GameSession.objects.select_for_update().get(pk=session_id)


def _question(question_id: int) -> Question:
    return Question.objects.select_related('round').get(pk=question_id)


def _require_running(session: GameSession) -> None:
    if session.status == Status.LOBBY:
        raise GameError('Игра ещё не началась')
    if session.status == Status.FINISHED:
        raise GameError('Игра уже завершена')


def _has_time_left(session: GameSession) -> bool:
    return session.deadline is not None and _now() < session.deadline


def _accepting_answers(session: GameSession) -> Question:
    """Возвращает активный вопрос, если он открыт и время ещё не вышло."""
    if session.phase != Phase.OPEN or session.active_question_id is None:
        raise GameError('Сейчас вопрос не принимает ответы')
    if session.deadline and _now() >= session.deadline:
        raise GameError('Время вышло')
    return _question(session.active_question_id)


def _played(session: GameSession) -> set:
    raw = session.played_questions if isinstance(session.played_questions, list) else []
    return {value for value in raw if isinstance(value, int)}


def _next_step(session: GameSession) -> Tuple[Optional[Round], Optional[Question]]:
    """Первый раунд (по порядку), где остались несыгранные вопросы, и первый такой вопрос."""
    played = _played(session)
    question = (
        Question.objects.filter(round__quiz_id=session.quiz_id)
        .exclude(pk__in=played)
        .select_related('round')
        .order_by('round__order', 'round__id', 'order', 'id')
        .first()
    )
    if question is None:
        return None, None
    return question.round, question


def _first_chooser(session: GameSession) -> Optional[Player]:
    """Первым на табло выбирает отстающий: так у него есть шанс отыграться."""
    return (
        Player.objects.filter(session=session)
        .order_by('-is_connected', 'score', 'joined_at', 'id')
        .first()
    )


def _start_question(session: GameSession, question: Question) -> Question:
    session.active_round = question.round
    session.active_question = question
    session.question_number += 1
    session.phase = Phase.OPEN
    session.deadline = _now() + timedelta(seconds=question.effective_time_limit)
    session.played_questions = sorted(_played(session) | {question.id})
    session.save(update_fields=[
        'active_round', 'active_question', 'question_number', 'phase', 'deadline', 'played_questions',
    ])
    return question


def _answer_points(question: Question, answer: Answer, correct: bool) -> int:
    """Очки за письменный ответ. В «Правде или мифе» уверенный ответ — ×2 или минус цена."""
    base = question.effective_points
    if question.is_true_false and answer.confident:
        return base * 2 if correct else -base
    return base if correct else 0


def _parse_token(token) -> Optional[uuid.UUID]:
    try:
        return uuid.UUID(str(token))
    except (TypeError, ValueError):
        return None


def max_players() -> int:
    return getattr(settings, 'GAME_MAX_PLAYERS', 100)


# ---------- запросы без изменения состояния ----------

def is_host(session_id, user_id: int) -> bool:
    return GameSession.objects.filter(pk=session_id, host_id=user_id).exists()


def session_id_by_code(code: str):
    return GameSession.objects.filter(join_code=(code or '').upper()).values_list('id', flat=True).first()


def open_deadline(session_id) -> Optional[Tuple[int, object]]:
    """(id вопроса, дедлайн), если вопрос сейчас открыт. Нужно, чтобы вернуть таймер после перезапуска."""
    row = (
        GameSession.objects
        .filter(pk=session_id, status=Status.RUNNING, phase=Phase.OPEN, deadline__isnull=False)
        .values_list('active_question_id', 'deadline')
        .first()
    )
    return row if row and row[0] is not None else None


# ---------- лобби ----------

def create_session(quiz: Quiz, host) -> GameSession:
    problems = quiz.validation_problems()
    if problems:
        raise GameError('Квиз не готов: ' + '; '.join(problems))
    return GameSession.objects.create(quiz=quiz, host=host)


@transaction.atomic
def join_player(session_id, nickname: str, token=None, channel_name: str = '') -> Tuple[Player, bool]:
    """Возвращает (игрок, переподключение?). С корректным токеном игрок возвращается с очками."""
    session = _lock(session_id)
    if session.status == Status.FINISHED:
        raise GameError('Игра уже завершена')

    token_uuid = _parse_token(token)
    if token_uuid is not None:
        player = Player.objects.filter(session=session, token=token_uuid).first()
        if player is not None:
            player.is_connected = True
            player.channel_name = channel_name
            player.save(update_fields=['is_connected', 'channel_name'])
            return player, True

    nickname = (nickname or '').strip()[:MAX_NICKNAME]
    if not nickname:
        raise GameError('Пустой ник')
    if Player.objects.filter(session=session).count() >= max_players():
        raise GameError('В игре уже максимум игроков')
    if Player.objects.filter(session=session, nickname=nickname).exists():
        raise GameError('Ник занят')
    try:
        with transaction.atomic():
            player = Player.objects.create(
                session=session, nickname=nickname, is_connected=True, channel_name=channel_name,
            )
    except IntegrityError:
        raise GameError('Ник занят')
    return player, False


def release_connection(player_id: int, channel_name: str) -> bool:
    """Помечает игрока «не в сети», только если закрывается ЕГО ТЕКУЩЕЕ соединение.

    Если игрок уже переподключился через новый сокет, закрытие старого ничего не меняет.
    Возвращает True, если статус действительно изменился.
    """
    updated = (
        Player.objects
        .filter(pk=player_id, channel_name=channel_name)
        .update(is_connected=False, channel_name='')
    )
    return bool(updated)


@transaction.atomic
def kick_player(session_id, player_id: int) -> None:
    session = _lock(session_id)
    player = Player.objects.filter(session=session, pk=player_id).first()
    if player is None:
        raise GameError('Игрок не найден')

    was_pending = (
        session.phase == Phase.LOCKED
        and Buzz.objects.filter(
            session=session, question_id=session.active_question_id,
            player=player, is_correct__isnull=True,
        ).exists()
    )
    was_chooser = session.chooser_id == player.id
    player.delete()

    if was_chooser:
        session.chooser = _first_chooser(session)
        session.save(update_fields=['chooser'])
    if was_pending:
        # Удалили того, чьё нажатие ждало решения: возвращаем вопрос в игру, чтобы он не завис.
        session.phase = Phase.OPEN if _has_time_left(session) else Phase.REVEALED
        session.save(update_fields=['phase'])


@transaction.atomic
def start_game(session_id) -> GameSession:
    session = _lock(session_id)
    if session.status != Status.LOBBY:
        raise GameError('Игра уже началась')
    session.status = Status.RUNNING
    session.started_at = _now()
    session.save(update_fields=['status', 'started_at'])
    return session


@transaction.atomic
def finish_game(session_id) -> GameSession:
    session = _lock(session_id)
    if session.status == Status.FINISHED:
        raise GameError('Игра уже завершена')
    session.status = Status.FINISHED
    session.finished_at = _now()
    session.save(update_fields=['status', 'finished_at'])
    return session


# ---------- вопросы ----------

@transaction.atomic
def open_question(session_id) -> Tuple[GameSession, Optional[Question]]:
    """Следующий шаг игры: открывает следующий вопрос или показывает табло «Своей игры».

    Возвращает (сессия, вопрос); вопрос None — показано табло, вопрос выберет игрок.
    """
    session = _lock(session_id)
    _require_running(session)
    if session.phase == Phase.BOARD:
        raise GameError('Сейчас выбирают вопрос на табло')
    if session.phase not in (Phase.IDLE, Phase.REVEALED):
        raise GameError('Сначала завершите текущий вопрос')

    round_, question = _next_step(session)
    if question is None:
        raise GameError('Вопросы закончились — завершите игру')

    if round_.round_type == RoundType.BOARD:
        new_round = session.active_round_id != round_.id
        if new_round or session.chooser_id is None:
            session.chooser = _first_chooser(session)
        session.active_round = round_
        session.active_question = None
        session.phase = Phase.BOARD
        session.deadline = None
        session.save(update_fields=['active_round', 'active_question', 'phase', 'deadline', 'chooser'])
        return session, None

    return session, _start_question(session, question)


@transaction.atomic
def pick_question(session_id, question_id: int, player_id: Optional[int] = None) -> Tuple[GameSession, Question]:
    """Выбор клетки на табло. player_id=None — выбирает ведущий (он может всегда)."""
    session = _lock(session_id)
    _require_running(session)
    if session.phase != Phase.BOARD:
        raise GameError('Сейчас нельзя выбрать вопрос')
    if player_id is not None:
        if session.chooser_id is not None and session.chooser_id != player_id:
            raise GameError('Сейчас выбирает другой игрок')
        if not Player.objects.filter(pk=player_id, session=session).exists():
            raise GameError('Игрок не найден')

    question = (
        Question.objects.select_related('round')
        .filter(pk=question_id, round_id=session.active_round_id)
        .first()
    )
    if question is None:
        raise GameError('Такого вопроса нет на табло')
    if question.id in _played(session):
        raise GameError('Этот вопрос уже сыгран')
    return session, _start_question(session, question)


@transaction.atomic
def skip_round(session_id) -> GameSession:
    """Досрочно закончить табло: оставшиеся клетки считаются сыгранными."""
    session = _lock(session_id)
    _require_running(session)
    if session.phase != Phase.BOARD:
        raise GameError('Закончить досрочно можно только раунд с табло')
    ids = Question.objects.filter(round_id=session.active_round_id).values_list('id', flat=True)
    session.played_questions = sorted(_played(session) | set(ids))
    session.phase = Phase.IDLE
    session.save(update_fields=['played_questions', 'phase'])
    return session


@transaction.atomic
def press_buzzer(session_id, player_id: int) -> Optional[Buzz]:
    """Нажатие кнопки. Возвращает Buzz, если нажатие выиграло; иначе None (без ошибки для игрока)."""
    session = _lock(session_id)
    if session.phase == Phase.LOCKED:
        return None  # кто-то уже нажал раньше
    _require_running(session)
    if session.phase != Phase.OPEN or session.active_question_id is None:
        raise GameError('Вопрос ещё не открыт или уже закрыт')

    question = _question(session.active_question_id)
    if not question.is_buzzer:
        raise GameError('В этом раунде отвечают письменно')
    if not Player.objects.filter(pk=player_id, session=session).exists():
        raise GameError('Игрок не найден')
    if Buzz.objects.filter(session=session, question=question, player_id=player_id).exists():
        return None  # этот игрок уже нажимал на этом вопросе

    # Условное обновление: только один запрос переведёт фазу из open в locked.
    won = (
        GameSession.objects
        .filter(pk=session.pk, phase=Phase.OPEN, deadline__gt=_now())
        .update(phase=Phase.LOCKED)
    )
    if not won:
        return None
    return Buzz.objects.create(session=session, question=question, player_id=player_id)


@transaction.atomic
def judge_buzz(session_id, correct: bool) -> Buzz:
    session = _lock(session_id)
    _require_running(session)
    if session.phase != Phase.LOCKED:
        raise GameError('Нет ответа на кнопку для проверки')

    buzz = (
        Buzz.objects.filter(session=session, question_id=session.active_question_id, is_correct__isnull=True)
        .select_related('player').first()
    )
    if buzz is None:
        raise GameError('Нет ответа на кнопку для проверки')

    question = _question(session.active_question_id)
    board = question.round.round_type == RoundType.BOARD
    buzz.is_correct = bool(correct)
    update = ['phase']
    if buzz.is_correct:
        buzz.points_awarded = question.effective_points
        session.phase = Phase.REVEALED
        if board:
            # Как в «Своей игре»: кто ответил верно, тот выбирает следующий вопрос.
            session.chooser_id = buzz.player_id
            update.append('chooser')
    else:
        # Штраф (если включён в раунде): за неверный ответ цена вопроса вычитается.
        buzz.points_awarded = -question.effective_points if question.round.wrong_penalty else 0
        # Вопрос снова открыт для остальных, кто ещё не нажимал (если такие есть и время не вышло).
        others_left = (
            Player.objects.filter(session=session, is_connected=True)
            .exclude(buzzes__session=session, buzzes__question=question)
            .exists()
        )
        session.phase = Phase.OPEN if _has_time_left(session) and others_left else Phase.REVEALED
    if buzz.points_awarded:
        Player.objects.filter(pk=buzz.player_id).update(score=F('score') + buzz.points_awarded)
    buzz.save(update_fields=['is_correct', 'points_awarded'])
    session.save(update_fields=update)
    return buzz


@transaction.atomic
def submit_answer(session_id, player_id: int, text: str, confident: bool = False) -> Answer:
    """Письменный ответ (или флажок «Правда/Миф»). Пока вопрос открыт, ответ можно поменять."""
    session = _lock(session_id)
    _require_running(session)
    question = _accepting_answers(session)
    if question.is_buzzer:
        raise GameError('В этом раунде отвечают кнопкой')

    text = (text if isinstance(text, str) else '').strip()[:MAX_ANSWER]
    if question.is_true_false:
        value = truth_value(text)
        if value is None:
            raise GameError('Выберите «Правда» или «Миф»')
        text = TRUTH_LABELS[value]
    else:
        confident = False
    if not text:
        raise GameError('Пустой ответ')
    if not Player.objects.filter(pk=player_id, session=session).exists():
        raise GameError('Игрок не найден')

    answer, _ = Answer.objects.update_or_create(
        session=session,
        player_id=player_id,
        question=question,
        defaults={'text': text, 'confident': bool(confident)},
    )
    return answer


@transaction.atomic
def hurry_if_all_answered(session_id) -> Optional[Tuple[int, object]]:
    """Все игроки в сети ответили — не ждём конца таймера: вопрос закроется через HURRY_SECONDS.

    Возвращает (id вопроса, новый дедлайн), если дедлайн сдвинут; иначе None.
    """
    session = _lock(session_id)
    if session.status != Status.RUNNING or session.phase != Phase.OPEN:
        return None
    if session.active_question_id is None or session.deadline is None:
        return None
    question = _question(session.active_question_id)
    if question.is_buzzer:
        return None
    online = set(Player.objects.filter(session=session, is_connected=True).values_list('id', flat=True))
    if not online:
        return None
    answered = set(
        Answer.objects.filter(session=session, question=question).values_list('player_id', flat=True)
    )
    if not online <= answered:
        return None
    soon = _now() + timedelta(seconds=HURRY_SECONDS)
    if session.deadline <= soon:
        return None
    session.deadline = soon
    session.save(update_fields=['deadline'])
    return question.id, soon


@transaction.atomic
def reveal_question(session_id, question_id: Optional[int] = None) -> Optional[GameSession]:
    """Закрывает вопрос и показывает ответ.

    Ведущий вызывает без question_id (ошибка, если вопроса нет).
    Таймер вызывает с question_id: тогда ничего не делает, если вопрос уже сменился
    или ждёт решения ведущего по кнопке.
    """
    session = _lock(session_id)
    timer_call = question_id is not None

    def _fail(message):
        if timer_call:
            return None
        raise GameError(message)

    if session.status != Status.RUNNING:
        return _fail('Игра не идёт')
    if session.active_question_id is None or session.phase not in (Phase.OPEN, Phase.LOCKED):
        return _fail('Нет открытого вопроса')
    if timer_call and (question_id != session.active_question_id or session.phase == Phase.LOCKED):
        return None

    question = _question(session.active_question_id)

    if session.phase == Phase.LOCKED:
        # Ведущий закрыл вопрос, не проверив нажатие — считаем его неверным.
        Buzz.objects.filter(session=session, question=question, is_correct__isnull=True).update(is_correct=False)

    if not question.is_buzzer:
        for answer in Answer.objects.filter(session=session, question=question, is_correct__isnull=True):
            correct = question.accepts(answer.text)
            answer.is_correct = correct
            answer.points_awarded = _answer_points(question, answer, correct)
            answer.save(update_fields=['is_correct', 'points_awarded'])
            if answer.points_awarded:
                Player.objects.filter(pk=answer.player_id).update(score=F('score') + answer.points_awarded)

    session.phase = Phase.REVEALED
    session.save(update_fields=['phase'])
    return session


@transaction.atomic
def judge_answer(session_id, answer_id: int, correct: bool) -> Answer:
    """Ручная проверка текстового ответа. Пересчитывает очки, если решение изменилось."""
    session = _lock(session_id)
    _require_running(session)
    answer = Answer.objects.select_related('question__round').filter(pk=answer_id, session=session).first()
    if answer is None:
        raise GameError('Ответ не найден')

    new_points = _answer_points(answer.question, answer, bool(correct))
    delta = new_points - answer.points_awarded
    if delta:
        Player.objects.filter(pk=answer.player_id).update(score=F('score') + delta)
    answer.is_correct = bool(correct)
    answer.points_awarded = new_points
    answer.save(update_fields=['is_correct', 'points_awarded'])
    return answer


# ---------- обслуживание ----------

def cleanup_sessions(finished_days: int = 7, stale_hours: int = 24) -> Dict[str, int]:
    """Удаляет старые игры: завершённые дольше `finished_days` дней и брошенные дольше `stale_hours` часов."""
    now = _now()
    session_key = GameSession._meta.label  # 'game.GameSession'
    _, deleted = GameSession.objects.filter(
        status=Status.FINISHED, finished_at__lt=now - timedelta(days=finished_days),
    ).delete()
    finished = deleted.get(session_key, 0)
    _, deleted = GameSession.objects.exclude(status=Status.FINISHED).filter(
        created_at__lt=now - timedelta(hours=stale_hours),
    ).delete()
    abandoned = deleted.get(session_key, 0)
    return {'finished': finished, 'abandoned': abandoned}
