"""Снимок состояния игры для клиентов. Только чтение — ничего не меняет в БД."""
from typing import Any, Dict, List, Optional

from django.utils import timezone

from quizzes.models import MYTH, TRUTH, TRUTH_LABELS, Question, truth_value

from .constants import Phase, RoundType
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
        'category': question.category,
        'image_url': question.image.url if question.image else None,
        'round_type': question.round.round_type,
        'round_title': question.round.title,
        'points': question.effective_points,
        'penalty': question.is_buzzer and question.round.wrong_penalty,
        'time_limit': question.effective_time_limit,
        'deadline': _iso(session.deadline),
    }


def _board_block(session: GameSession) -> Optional[Dict[str, Any]]:
    """Табло «Своей игры»: строки — категории, в строке клетки по возрастанию цены."""
    round_ = session.active_round
    if round_ is None or round_.round_type != RoundType.BOARD:
        return None
    played = set(session.played_questions if isinstance(session.played_questions, list) else [])
    categories: List[Dict[str, Any]] = []
    index: Dict[str, int] = {}
    for q in Question.objects.filter(round=round_).order_by('order', 'id'):
        name = q.category.strip() or 'Без темы'
        if name not in index:
            index[name] = len(categories)
            categories.append({'name': name, 'cells': []})
        points = q.points if q.points is not None else round_.points
        categories[index[name]]['cells'].append({'id': q.id, 'points': points, 'played': q.id in played})
    for category in categories:
        category['cells'].sort(key=lambda cell: cell['points'])
    left = sum(1 for c in categories for cell in c['cells'] if not cell['played'])
    # Столбцы — цены, как в редакторе: у темы без вопроса за 300 на месте 300 пустая клетка (None).
    # Если у темы две клетки с одной ценой, раскладка по ценам невозможна — клетки идут подряд.
    prices = sorted({cell['points'] for c in categories for cell in c['cells']})
    if all(len({cell['points'] for cell in c['cells']}) == len(c['cells']) for c in categories):
        for category in categories:
            by_price = {cell['points']: cell for cell in category['cells']}
            category['cells'] = [by_price.get(price) for price in prices]
    chooser = session.chooser
    return {
        'round_title': round_.title,
        'categories': categories,
        'columns': max((len(c['cells']) for c in categories), default=0),
        'left': left,
        'chooser': {'player_id': chooser.id, 'nickname': chooser.nickname} if chooser else None,
    }


def _reveal_block(question: Question, buzzes: List[Buzz], answers: List[Answer]) -> Dict[str, Any]:
    true_false = question.round.round_type == RoundType.TRUE_FALSE
    results = [
        {'player_id': b.player_id, 'nickname': b.player.nickname,
         'is_correct': b.is_correct, 'points': b.points_awarded}
        for b in buzzes if b.is_correct is not None
    ]
    for a in answers:
        if a.is_correct is None:
            continue
        item = {'player_id': a.player_id, 'nickname': a.player.nickname,
                'is_correct': a.is_correct, 'points': a.points_awarded}
        if true_false:
            item['choice'] = truth_value(a.text)
            item['confident'] = a.confident
        results.append(item)
    block = {'correct_answer': question.correct_answer, 'results': results}
    if true_false:
        verdict = truth_value(question.correct_answer)
        block['verdict'] = verdict
        block['explanation'] = question.explanation
        block['correct_answer'] = TRUTH_LABELS.get(verdict, question.correct_answer)
        block['tally'] = {
            TRUTH: sum(1 for r in results if r.get('choice') == TRUTH),
            MYTH: sum(1 for r in results if r.get('choice') == MYTH),
        }
    return block


def _host_block(buzzes: List[Buzz], answers: List[Answer], pending: Optional[Buzz]) -> Dict[str, Any]:
    return {
        'pending_buzz_id': pending.id if pending else None,
        'answers': [
            {'id': a.id, 'player_id': a.player_id, 'nickname': a.player.nickname,
             'text': a.text, 'confident': a.confident, 'is_correct': a.is_correct}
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
    session = GameSession.objects.select_related('quiz', 'active_round', 'chooser').get(pk=session_id)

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
        'round': None,
        'board': None,
    }
    if host:
        state['host'] = {'pending_buzz_id': None, 'answers': [], 'buzzes': []}

    if session.status == 'running' and session.active_round is not None:
        state['round'] = {'id': session.active_round.id, 'title': session.active_round.title,
                          'type': session.active_round.round_type}
        state['board'] = _board_block(session)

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
