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

from quizzes.models import Question, Quiz

from .constants import Phase, Status
from .models import Answer, Buzz, GameSession, Player
from .state import build_state  # noqa: F401  (реэкспорт для обратной совместимости)

MAX_NICKNAME = 30
MAX_ANSWER = 300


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


def _next_question_id(session: GameSession) -> Optional[int]:
    ids = list(
        Question.objects.filter(round__quiz_id=session.quiz_id)
        .order_by('round__order', 'round__id', 'order', 'id')
        .values_list('id', flat=True)
    )
    if not ids:
        return None
    if session.active_question_id is None:
        return ids[0]
    if session.active_question_id not in ids:
        return None
    index = ids.index(session.active_question_id)
    return ids[index + 1] if index + 1 < len(ids) else None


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
    player.delete()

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
def open_question(session_id) -> Tuple[GameSession, Question]:
    session = _lock(session_id)
    _require_running(session)
    if session.phase not in (Phase.IDLE, Phase.REVEALED):
        raise GameError('Сначала завершите текущий вопрос')

    next_id = _next_question_id(session)
    if next_id is None:
        raise GameError('Вопросы закончились — завершите игру')
    question = _question(next_id)

    session.active_round = question.round
    session.active_question = question
    session.question_number += 1
    session.phase = Phase.OPEN
    session.deadline = _now() + timedelta(seconds=question.effective_time_limit)
    session.save(update_fields=['active_round', 'active_question', 'question_number', 'phase', 'deadline'])
    return session, question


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
    buzz.is_correct = bool(correct)
    if buzz.is_correct:
        buzz.points_awarded = question.effective_points
        Player.objects.filter(pk=buzz.player_id).update(score=F('score') + buzz.points_awarded)
        session.phase = Phase.REVEALED
    else:
        # Неверный ответ: вопрос снова открыт для остальных, кто ещё не нажимал.
        session.phase = Phase.OPEN if _has_time_left(session) else Phase.REVEALED
    buzz.save(update_fields=['is_correct', 'points_awarded'])
    session.save(update_fields=['phase'])
    return buzz


@transaction.atomic
def submit_answer(session_id, player_id: int, text: str) -> Answer:
    session = _lock(session_id)
    _require_running(session)
    question = _accepting_answers(session)
    if question.is_buzzer:
        raise GameError('В этом раунде отвечают кнопкой')

    text = (text or '').strip()[:MAX_ANSWER]
    if not text:
        raise GameError('Пустой ответ')
    if not Player.objects.filter(pk=player_id, session=session).exists():
        raise GameError('Игрок не найден')

    answer, _ = Answer.objects.update_or_create(
        session=session,
        player_id=player_id,
        question=question,
        defaults={'text': text},
    )
    return answer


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
            answer.points_awarded = question.effective_points if correct else 0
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

    new_points = answer.question.effective_points if correct else 0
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
