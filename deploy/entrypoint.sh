#!/bin/sh
# Запуск контейнера приложения: миграции и сбор статики, затем основной процесс (CMD).
set -e

if [ "${SKIP_MIGRATE:-0}" != "1" ]; then
    echo "→ Применяю миграции"
    python manage.py migrate --noinput
fi

if [ "${SKIP_COLLECTSTATIC:-0}" != "1" ]; then
    echo "→ Собираю статику"
    python manage.py collectstatic --noinput --clear -v 0
fi

exec "$@"
