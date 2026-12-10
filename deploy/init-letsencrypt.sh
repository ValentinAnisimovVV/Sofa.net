#!/bin/sh
# Первый выпуск HTTPS-сертификата Let's Encrypt. Запускать один раз на сервере, до `docker compose up -d`.
# Домен уже должен указывать на IP сервера (A-запись), порт 80 — свободен и открыт.
#
#   ./deploy/init-letsencrypt.sh
#
# Дальше сертификат продлевает сервис certbot из docker-compose.yml.
set -e
cd "$(dirname "$0")/.."

if [ ! -f .env ]; then
    echo "Нет файла .env — скопируйте .env.production.example в .env и заполните." >&2
    exit 1
fi

# Читаем только нужные переменные из .env (без выполнения файла).
DOMAIN=$(grep -E '^DOMAIN=' .env | tail -n1 | cut -d= -f2- | tr -d '"'"'"' \r')
EMAIL=$(grep -E '^LETSENCRYPT_EMAIL=' .env | tail -n1 | cut -d= -f2- | tr -d '"'"'"' \r')

if [ -z "$DOMAIN" ] || [ -z "$EMAIL" ]; then
    echo "Заполните DOMAIN и LETSENCRYPT_EMAIL в .env" >&2
    exit 1
fi

if [ -d "deploy/certbot/conf/live/$DOMAIN" ]; then
    echo "Сертификат для $DOMAIN уже есть — ничего не делаю."
    exit 0
fi

mkdir -p deploy/certbot/conf deploy/certbot/www

# Если nginx уже запущен, он занимает порт 80.
docker compose stop nginx 2>/dev/null || true

# STAGING=1 ./deploy/init-letsencrypt.sh — тестовый сертификат (без лимитов Let's Encrypt).
STAGING_FLAG=""
[ "${STAGING:-0}" = "1" ] && STAGING_FLAG="--staging"

docker compose run --rm -p 80:80 --entrypoint certbot certbot \
    certonly --standalone $STAGING_FLAG \
    -d "$DOMAIN" \
    --email "$EMAIL" --agree-tos --no-eff-email \
    --non-interactive

echo "Готово: сертификат для $DOMAIN выпущен. Запустите: docker compose up -d"
