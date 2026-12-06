"""Снимок состояния игры для клиентов. Только чтение — ничего не меняет в БД."""
from typing import Any, Dict, List, Optional

from django.utils import timezone

from quizzes.models import Question

from .constants import Phase
from .models import Answer, Buzz, GameSession, Player


def _iso(value) -> Optional[str]:
    return value.isoformat() if value else None


def _players_block(session: GameSession) -> List[Dict[str, Any]]:
    players = Player.objects.filter(session=session).order_by('-score', 'joined_at', 'id')
    return [
        {'id': p.id, 'nickname': p.nickname, 'score': p.score, 'is_connected': p.is_connected}
        for p in players
    ]


def _question_block(session: GameSession, question: Question) -> Dict[str, Any]:
    return {
        'id': question.id,
        'number': session.question_number,
        'text': question.text,
        'image_url': question.image.url if question.image else None,
        'round_type': question.round.round_type,
        'round_title': question.round.title,
        'points': question.effective_points,
        'time_limit': question.effective_time_limit,
        'deadline': _iso(session.deadline),
    }


def _reveal_block(question: Question, buzzes: List[Buzz], answers: List[Answer]) -> Dict[str, Any]:
    results = [
        {'player_id': b.player_id, 'nickname': b.player.nickname,
         'is_correct': b.is_correct, 'points': b.points_awarded}
        for b in buzzes if b.is_correct is not None
    ]
    results += [
        {'player_id': a.player_id, 'nickname': a.player.nickname,
         'is_correct': a.is_correct, 'points': a.points_awarded}
        for a in answers if a.is_correct is not None
    ]
    return {'correct_answer': question.correct_answer, 'results': results}


def _host_block(buzzes: List[Buzz], answers: List[Answer], pending: Optional[Buzz]) -> Dict[str, Any]:
    return {
        'pending_buzz_id': pending.id if pending else None,
        'answers': [
            {'id': a.id, 'player_id': a.player_id, 'nickname': a.player.nickname,
             'text': a.text, 'is_correct': a.is_correct}
            for a in answers
        ],
        'buzzes': [
            {'id': b.id, 'player_id': b.player_id, 'nickname': b.player.nickname,
             'is_correct': b.is_correct}
            for b in buzzes
        ],
    }


def build_state(session_id, host: bool = False) -> Dict[str, Any]:
    """Состояние игры. Для ведущего (host=True) добавляется раздел 'host' с ответами игроков."""
    session = GameSession.objects.select_related('quiz').get(pk=session_id)

    state: Dict[str, Any] = {
        'type': 'state',
        'join_code': session.join_code,
        'quiz_title': session.quiz.title,
        'status': session.status,
        'phase': session.phase,
        'question_number': session.question_number,
        'total_questions': Question.objects.filter(round__quiz_id=session.quiz_id).count(),
        'server_now': timezone.now().isoformat(),
        'players': _players_block(session),
        'question': None,
        'buzzed_player_ids': [],
        'answered_player_ids': [],
        'locked_by': None,
        'reveal': None,
    }
    if host:
        state['host'] = {'pending_buzz_id': None, 'answers': [], 'buzzes': []}

    if session.active_question_id is None:
        return state

    question = Question.objects.select_related('round').get(pk=session.active_question_id)
    buzzes = list(
        Buzz.objects.filter(session=session, question=question)
        .select_related('player').order_by('created_at', 'id')
    )
    answers = list(
        Answer.objects.filter(session=session, question=question)
        .select_related('player').order_by('submitted_at', 'id')
    )
    pending = next((b for b in buzzes if b.is_correct is None), None)

    state['question'] = _question_block(session, question)
    state['buzzed_player_ids'] = [b.player_id for b in buzzes]
    state['answered_player_ids'] = [a.player_id for a in answers]
    if session.phase == Phase.LOCKED and pending:
        state['locked_by'] = {'player_id': pending.player_id, 'nickname': pending.player.nickname}
    if session.phase == Phase.REVEALED:
        state['reveal'] = _reveal_block(question, buzzes, answers)
    if host:
        state['host'] = _host_block(buzzes, answers, pending)
    return state
