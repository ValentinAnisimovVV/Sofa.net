"""Проверка здоровья контейнера: GET /healthz/ изнутри контейнера.

Host берётся из DJANGO_ALLOWED_HOSTS (иначе Django ответит 400), а X-Forwarded-Proto: https
нужен, чтобы при DJANGO_HTTPS=1 не было редиректа на https.
"""
import os
import sys
import urllib.request

hosts = [h.strip() for h in os.environ.get('DJANGO_ALLOWED_HOSTS', '').split(',') if h.strip()]
host = next((h.lstrip('.') for h in hosts if h != '*'), 'localhost')

request = urllib.request.Request(
    'http://127.0.0.1:8000/healthz/',
    headers={'Host': host, 'X-Forwarded-Proto': 'https'},
)
try:
    with urllib.request.urlopen(request, timeout=4) as response:
        sys.exit(0 if response.status == 200 else 1)
except Exception as exc:  # noqa: BLE001 — любой сбой = контейнер нездоров
    print(f'healthcheck failed: {exc}', file=sys.stderr)
    sys.exit(1)
