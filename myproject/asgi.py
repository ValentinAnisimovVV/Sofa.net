"""
ASGI config for myproject project.

It exposes the ASGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/5.2/howto/deployment/asgi/
"""

import os

from django.core.asgi import get_asgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'myproject.settings')

# Сначала инициализируется Django (реестр приложений), и только потом импорты,
# которые тянут модели (маршруты WebSocket → консьюмеры → модели).
django_asgi_app = get_asgi_application()

from channels.auth import AuthMiddlewareStack  # noqa: E402
from channels.routing import ProtocolTypeRouter, URLRouter  # noqa: E402
from channels.security.websocket import AllowedHostsOriginValidator  # noqa: E402
from django.conf import settings  # noqa: E402

from game.routing import websocket_urlpatterns  # noqa: E402
from game.security import SameHostOriginMiddleware  # noqa: E402

# Явный список хостов — проверяем Origin по нему. В режиме разработки (ALLOWED_HOSTS = ['*'])
# список ничего не проверял бы, поэтому там пускаем только страницы с тем же хостом.
origin_guard = SameHostOriginMiddleware if '*' in settings.ALLOWED_HOSTS else AllowedHostsOriginValidator

application = ProtocolTypeRouter({
    'http': django_asgi_app,
    'websocket': origin_guard(AuthMiddlewareStack(URLRouter(websocket_urlpatterns))),
})
