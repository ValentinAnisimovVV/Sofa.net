"""Защита WebSocket от подключений со сторонних сайтов."""
from urllib.parse import urlparse

from channels.security.websocket import WebsocketDenier


def origin_matches_host(headers):
    """Origin (если он есть) должен указывать на тот же хост, к которому подключаются.

    Браузер всегда присылает Origin при WebSocket-подключении, поэтому страница другого сайта
    не сможет подключиться от имени ведущего. Клиенты без Origin (не браузеры) пропускаются:
    у них нет чужих cookie, которые можно было бы использовать.
    """
    origin = headers.get(b'origin')
    if origin is None:
        return True
    host = headers.get(b'host')
    if host is None:
        return False
    try:
        origin_host = urlparse(origin.decode('latin1')).netloc.lower()
    except ValueError:
        return False
    return bool(origin_host) and origin_host == host.decode('latin1').lower()


class SameHostOriginMiddleware:
    """Для режима разработки (ALLOWED_HOSTS = ['*']): пускает только страницы того же хоста."""

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope['type'] == 'websocket' and not origin_matches_host(dict(scope.get('headers', []))):
            return await WebsocketDenier()(scope, receive, send)
        return await self.inner(scope, receive, send)
