import base64
import io

import qrcode
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from accounts.views import client_ip
from quizzes.models import Quiz

from . import services
from .models import GameSession
from .ratelimit import WindowCounter
from .services import GameError

# Неверные коды комнаты, введённые на главной, с одного IP в минуту (защита от перебора).
JOIN_FAIL_LIMITER = WindowCounter(limit=getattr(settings, 'GAME_WS_FAILED_LOOKUPS_PER_MINUTE', 10), window=60)


def home(request):
    return render(request, 'game/home.html')


def join_by_code(request):
    """Форма «Код комнаты» на главной: ведёт на страницу игрока, если такая игра есть."""
    code = ''.join((request.GET.get('code') or '').split()).upper()[:8]
    if not code:
        return redirect('home')
    ip = client_ip(request)
    if JOIN_FAIL_LIMITER.over_limit(ip):
        messages.error(request, 'Слишком много попыток. Подождите минуту и попробуйте снова.')
        return redirect('home')
    if not GameSession.objects.filter(join_code=code).exists():
        JOIN_FAIL_LIMITER.hit(ip)
        messages.error(request, f'Игра с кодом {code} не найдена. Проверьте код у ведущего.')
        return redirect(reverse('home') + '#join')
    return redirect('player_screen', join_code=code)


@login_required
def quiz_list(request):
    quizzes = (
        Quiz.objects.visible_to(request.user)
        .select_related('author')
        .annotate(questions_total=Count('rounds__questions', distinct=True))
    )
    items = [
        {'quiz': quiz, 'mine': quiz.author_id == request.user.id, 'problems': quiz.validation_problems()}
        for quiz in quizzes
    ]
    return render(request, 'game/quizzes.html', {'items': items})


@login_required
@require_POST
def create_session(request):
    quiz_id = request.POST.get('quiz_id', '')
    if not quiz_id.isdigit():
        raise Http404
    quiz = get_object_or_404(Quiz.objects.visible_to(request.user), pk=int(quiz_id))
    try:
        session = services.create_session(quiz, request.user)
    except GameError as exc:
        messages.error(request, str(exc))
        return redirect('quiz_list')
    return redirect(reverse('host_screen', args=[session.id]))


def _qr_base64(text):
    buf = io.BytesIO()
    qrcode.make(text).save(buf, format='PNG')
    return base64.b64encode(buf.getvalue()).decode()


def _join_info(request, session):
    """Адрес входа для игроков и признак «QR не откроется на телефоне»."""
    base = settings.PUBLIC_BASE_URL or request.build_absolute_uri('/').rstrip('/')
    join_url = f'{base}/join/{session.join_code}/'
    local_only = any(host in base for host in ('localhost', '127.0.0.1', '[::1]'))
    return join_url, local_only


@login_required
def host_screen(request, session_id):
    session = get_object_or_404(GameSession.objects.select_related('quiz'), pk=session_id)
    if session.host_id != request.user.id:
        raise PermissionDenied

    join_url, local_only = _join_info(request, session)
    return render(request, 'game/host.html', {
        'session': session,
        'xmas': session.quiz.christmas,
        'qr': _qr_base64(join_url),
        'join_url': join_url,
        'local_only': local_only,
        'screen_url': reverse('room_screen', args=[session.join_code]),
        'config': {'wsPath': f'/ws/host/{session.id}/', 'joinUrl': join_url},
    })


def room_screen(request, join_code):
    """Экран для зала (проектор). Ответов игроков нет никогда.

    Если экран открыл сам ведущий (вошёл в аккаунт), внизу появляются кнопки управления:
    можно вести игру прямо с ноутбука, подключённого к проектору (или кликером).
    """
    session = get_object_or_404(
        GameSession.objects.select_related('quiz'),
        join_code=join_code.upper(),
    )
    join_url, _ = _join_info(request, session)
    config = {'wsPath': f'/ws/screen/{session.join_code}/'}
    is_host = request.user.is_authenticated and session.host_id == request.user.id
    if is_host:
        config['hostWsPath'] = f'/ws/host/{session.id}/'
    return render(request, 'game/screen.html', {
        'session': session,
        'xmas': session.quiz.christmas,
        'qr': _qr_base64(join_url),
        'join_url': join_url,
        'is_host': is_host,
        'config': config,
    })


def player_screen(request, join_code):
    session = get_object_or_404(
        GameSession.objects.select_related('quiz'),
        join_code=join_code.upper(),
    )
    return render(request, 'game/player.html', {
        'session': session,
        'xmas': session.quiz.christmas,
        'config': {'code': session.join_code, 'wsPath': f'/ws/play/{session.join_code}/'},
    })
