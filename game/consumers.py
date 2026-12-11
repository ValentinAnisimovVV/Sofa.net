import asyncio
import json
import logging
import re

from channels.db import database_sync_to_async as db
from channels.generic.websocket import AsyncWebsocketConsumer
from channels.layers import get_channel_layer
from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist
from django.utils import timezone

from . import services
from .ratelimit import TokenBucket, WindowCounter
from .services import GameError

logger = logging.getLogger(__name__)

# Таймеры закрытия вопросов: session_id -> asyncio.Task. Один активный таймер на игру.
_expiry_tasks = {}

ACTION_RE = re.compile(r'^[a-z_]{1,40}$')

# Коды закрытия WebSocket. Соединение сначала принимается, а затем закрывается с кодом,
# иначе браузер видит только безликое 1006 и бесконечно переподключается.
CLOSE_FORBIDDEN = 4403
CLOSE_NOT_FOUND = 4404
CLOSE_RATE_LIMITED = 4429

# Ограничения на подключения по IP (защита от перебора кодов комнат и флуда).
_connect_limiter = WindowCounter(limit=getattr(settings, 'GAME_WS_CONNECTS_PER_MINUTE', 120), window=60)
_lookup_fail_limiter = WindowCounter(limit=getattr(settings, 'GAME_WS_FAILED_LOOKUPS_PER_MINUTE', 10), window=60)


def _setting(name, default):
    return getattr(settings, name, default)


def client_ip(scope):
    client = scope.get('client')
    return client[0] if client else 'unknown'


def group_all(session_id):
    """Все игроки и экраны зала."""
    return f'game_{session_id}'


def group_host(session_id):
    """Ведущий сессии."""
    return f'host_{session_id}'


def group_player(player_id):
    """Личный канал игрока (для удаления из игры)."""
    return f'player_{player_id}'


def _to_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        raise GameError('Некорректный идентификатор')


async def publish_state(session_id):
    """Рассылает состояние: игрокам и экрану зала — общее, ведущему — расширенное."""
    layer = get_channel_layer()
    common = await db(services.build_state)(session_id)
    host = await db(services.build_state)(session_id, host=True)
    await layer.group_send(group_all(session_id), {'type': 'game.event', 'payload': common})
    await layer.group_send(group_host(session_id), {'type': 'game.event', 'payload': host})


async def safe_publish_state(session_id):
    """Рассылка, которая не роняет вызывающего (например, при закрытии сокета)."""
    try:
        await publish_state(session_id)
    except Exception:
        logger.warning('Не удалось разослать состояние (session=%s)', session_id, exc_info=True)


def has_expiry(session_id):
    task = _expiry_tasks.get(str(session_id))
    return task is not None and not task.done()


def schedule_expiry(session_id, question_id, deadline):
    """Закрывает вопрос автоматически, когда кончается время."""
    cancel_expiry(session_id)
    delay = max(0.0, (deadline - timezone.now()).total_seconds())
    _expiry_tasks[str(session_id)] = asyncio.create_task(
        _expire(str(session_id), question_id, delay)
    )


def cancel_expiry(session_id):
    task = _expiry_tasks.pop(str(session_id), None)
    if task is not None:
        task.cancel()


async def _expire(session_id, question_id, delay):
    try:
        await asyncio.sleep(delay)
        revealed = await db(services.reveal_question)(session_id, question_id=question_id)
        if revealed is not None:
            await publish_state(session_id)
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception('Не удалось закрыть вопрос по таймеру (session=%s)', session_id)


class BaseGameConsumer(AsyncWebsocketConsumer):
    session_id = None
    group = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._bucket = TokenBucket(
            capacity=_setting('GAME_WS_BURST', 15),
            rate=_setting('GAME_WS_RATE', 5),
        )
        self._violations = 0

    async def reject(self, code):
        """Принимает соединение и сразу закрывает его с кодом, который увидит браузер."""
        await self.accept()
        await self.close(code=code)

    async def send_json(self, payload):
        await self.send(text_data=json.dumps(payload, ensure_ascii=False))

    async def send_error(self, message):
        await self.send_json({'type': 'error', 'message': message})

    async def game_event(self, event):
        await self.send_json(event['payload'])

    async def receive(self, text_data=None, bytes_data=None):
        if text_data is None:
            return
        if len(text_data) > _setting('GAME_WS_MAX_MESSAGE', 2048):
            await self.send_error('Сообщение слишком длинное')
            return
        if not self._bucket.allow():
            self._violations += 1
            if self._violations > _setting('GAME_WS_MAX_VIOLATIONS', 100):
                await self.close(code=CLOSE_RATE_LIMITED)
            return

        try:
            data = json.loads(text_data)
        except ValueError:
            await self.send_error('Некорректное сообщение')
            return
        if not isinstance(data, dict):
            await self.send_error('Некорректное сообщение')
            return

        action = data.get('action')
        handler = None
        if isinstance(action, str) and ACTION_RE.match(action):
            handler = getattr(self, f'action_{action}', None)
        if handler is None:
            await self.send_error('Неизвестное действие')
            return

        try:
            await handler(data)
        except GameError as exc:
            await self.send_error(str(exc))
        except ObjectDoesNotExist:
            # Например, игру удалили (через админку или очистку), пока сокет был открыт.
            await self.send_error('Игра не найдена')
            await self.close(code=CLOSE_NOT_FOUND)
        except Exception:
            logger.exception('Ошибка в обработчике %s (session=%s)', action, self.session_id)
            await self.send_error('Внутренняя ошибка сервера')


class HostConsumer(BaseGameConsumer):
    """Экран ведущего. Подключиться может только владелец сессии (проверка на сервере)."""

    async def connect(self):
        user = self.scope.get('user')
        session_id = str(self.scope['url_route']['kwargs']['session_id'])
        if user is None or not user.is_authenticated or not await db(services.is_host)(session_id, user.id):
            await self.reject(CLOSE_FORBIDDEN)
            return

        self.session_id = session_id
        self.group = group_host(session_id)
        await self.channel_layer.group_add(self.group, self.channel_name)
        await self.accept()
        await self.send_json(await db(services.build_state)(session_id, host=True))

        # После перезапуска сервера таймер потерян: возвращаем его, когда ведущий переподключился.
        due = await db(services.open_deadline)(session_id)
        if due and not has_expiry(session_id):
            schedule_expiry(session_id, due[0], due[1])

    async def disconnect(self, code):
        if self.group:
            await self.channel_layer.group_discard(self.group, self.channel_name)

    async def action_start_game(self, data):
        await db(services.start_game)(self.session_id)
        await publish_state(self.session_id)

    async def action_open_question(self, data):
        session, question = await db(services.open_question)(self.session_id)
        if question is not None:
            schedule_expiry(self.session_id, question.id, session.deadline)
        await publish_state(self.session_id)

    action_next_question = action_open_question

    async def action_pick_question(self, data):
        """Ведущий выбирает клетку на табло (например, за игрока, который замешкался)."""
        session, question = await db(services.pick_question)(self.session_id, _to_int(data.get('question_id')))
        schedule_expiry(self.session_id, question.id, session.deadline)
        await publish_state(self.session_id)

    async def action_skip_round(self, data):
        """Закончить табло досрочно и сразу перейти дальше."""
        await db(services.skip_round)(self.session_id)
        try:
            session, question = await db(services.open_question)(self.session_id)
            if question is not None:
                schedule_expiry(self.session_id, question.id, session.deadline)
        except GameError:
            pass  # вопросов больше нет — ведущий завершит игру
        await publish_state(self.session_id)

    async def action_reveal(self, data):
        await db(services.reveal_question)(self.session_id)
        cancel_expiry(self.session_id)
        await publish_state(self.session_id)

    async def action_judge_buzz(self, data):
        correct = bool(data.get('correct'))
        await db(services.judge_buzz)(self.session_id, correct)
        if correct:
            cancel_expiry(self.session_id)
        await publish_state(self.session_id)

    async def action_judge_answer(self, data):
        await db(services.judge_answer)(
            self.session_id, _to_int(data.get('answer_id')), bool(data.get('correct'))
        )
        await publish_state(self.session_id)

    async def action_kick_player(self, data):
        player_id = _to_int(data.get('player_id'))
        await db(services.kick_player)(self.session_id, player_id)
        await self.channel_layer.group_send(group_player(player_id), {'type': 'game.kicked'})
        await publish_state(self.session_id)

    async def action_finish_game(self, data):
        await db(services.finish_game)(self.session_id)
        cancel_expiry(self.session_id)
        await publish_state(self.session_id)

    async def action_resume(self, data):
        await self.send_json(await db(services.build_state)(self.session_id, host=True))


class CodeRoomConsumer(BaseGameConsumer):
    """Подключение по коду комнаты (без авторизации) с защитой от перебора и флуда."""

    async def connect(self):
        ip = client_ip(self.scope)
        if _connect_limiter.hit(ip) or _lookup_fail_limiter.over_limit(ip):
            await self.reject(CLOSE_RATE_LIMITED)
            return

        join_code = str(self.scope['url_route']['kwargs']['join_code'])
        session_id = await db(services.session_id_by_code)(join_code)
        if session_id is None:
            _lookup_fail_limiter.hit(ip)
            await self.reject(CLOSE_NOT_FOUND)
            return

        self.session_id = str(session_id)
        self.group = group_all(self.session_id)
        await self.channel_layer.group_add(self.group, self.channel_name)
        await self.accept()
        await self.send_json(await db(services.build_state)(self.session_id))

    async def disconnect(self, code):
        if self.group:
            await self.channel_layer.group_discard(self.group, self.channel_name)

    async def action_resume(self, data):
        await self.send_json(await db(services.build_state)(self.session_id))


class PlayerConsumer(CodeRoomConsumer):
    """Экран игрока."""
    player_id = None

    async def disconnect(self, code):
        await super().disconnect(code)
        if self.player_id is not None:
            # Меняем статус, только если закрылось текущее соединение игрока (а не старое, уже заменённое).
            released = await db(services.release_connection)(self.player_id, self.channel_name)
            await self.channel_layer.group_discard(group_player(self.player_id), self.channel_name)
            if released:
                await safe_publish_state(self.session_id)

    def _require_joined(self):
        if self.player_id is None:
            raise GameError('Сначала войдите в игру')

    async def action_join(self, data):
        if self.player_id is not None:
            raise GameError('Вы уже в игре')
        player, _ = await db(services.join_player)(
            self.session_id, data.get('nickname'), data.get('token'), self.channel_name,
        )
        self.player_id = player.id
        await self.channel_layer.group_add(group_player(player.id), self.channel_name)
        await self.send_json({
            'type': 'joined',
            'player_id': player.id,
            'nickname': player.nickname,
            'token': str(player.token),
        })
        await publish_state(self.session_id)

    async def action_buzz(self, data):
        self._require_joined()
        buzz = await db(services.press_buzzer)(self.session_id, self.player_id)
        if buzz is not None:
            await publish_state(self.session_id)

    async def action_submit_answer(self, data):
        self._require_joined()
        answer = await db(services.submit_answer)(
            self.session_id, self.player_id, data.get('text'), bool(data.get('confident')),
        )
        await self.send_json({
            'type': 'answer_saved', 'question_id': answer.question_id,
            'text': answer.text, 'confident': answer.confident,
        })
        hurry = await db(services.hurry_if_all_answered)(self.session_id)
        if hurry is not None:
            schedule_expiry(self.session_id, hurry[0], hurry[1])
        await publish_state(self.session_id)

    async def action_pick_question(self, data):
        self._require_joined()
        session, question = await db(services.pick_question)(
            self.session_id, _to_int(data.get('question_id')), self.player_id,
        )
        schedule_expiry(self.session_id, question.id, session.deadline)
        await publish_state(self.session_id)

    async def game_kicked(self, event):
        await self.send_json({'type': 'kicked'})
        await self.close()


class ScreenConsumer(CodeRoomConsumer):
    """Экран для зала (проектор): только смотрит, ответы игроков не приходят.

    Если экран открыл сам ведущий, страница отдельно подключается к сокету ведущего
    (/ws/host/…) — там проверяется владелец, и через него идут кнопки управления.
    """
