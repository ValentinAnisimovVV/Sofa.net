from django.urls import path

from . import consumers

websocket_urlpatterns = [
    path('ws/host/<uuid:session_id>/', consumers.HostConsumer.as_asgi()),
    path('ws/play/<str:join_code>/', consumers.PlayerConsumer.as_asgi()),
    path('ws/screen/<str:join_code>/', consumers.ScreenConsumer.as_asgi()),
]
