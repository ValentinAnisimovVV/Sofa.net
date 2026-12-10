#!/bin/sh
# Резервная копия базы и картинок вопросов в ./backups (храним 14 последних).
# Вручную:  ./deploy/backup.sh
# По расписанию (cron на сервере, каждую ночь в 4:00):
#   0 4 * * * cd /opt/sofa && ./deploy/backup.sh >> backups/backup.log 2>&1
set -e
cd "$(dirname "$0")/.."
mkdir -p backups
STAMP=$(date +%Y%m%d-%H%M%S)

docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom' \
    > "backups/db-$STAMP.dump"
docker compose run --rm --no-deps -T --entrypoint tar web -C /app -czf - media \
    > "backups/media-$STAMP.tar.gz"

# Удаляем старые копии, оставляем 14 последних каждого вида.
ls -1t backups/db-*.dump 2>/dev/null | tail -n +15 | xargs -r rm --
ls -1t backups/media-*.tar.gz 2>/dev/null | tail -n +15 | xargs -r rm --

echo "Копия готова: backups/db-$STAMP.dump, backups/media-$STAMP.tar.gz"
# Восстановление базы:
#   docker compose exec -T db sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists' < backups/db-XXXX.dump
