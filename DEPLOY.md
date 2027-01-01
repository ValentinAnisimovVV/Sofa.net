# Деплой Sofa.net на сервер

Один VPS с Docker: nginx (HTTPS, статика, WebSocket) → daphne (Django + Channels) → PostgreSQL и Redis.
Сертификат Let's Encrypt выпускается и продлевается автоматически.

```
интернет ─► nginx :80/:443 ─┬─ /static/, /media/  (файлы из томов)
                            ├─ /ws/               ─► web:8000 (daphne, WebSocket)
                            └─ всё остальное       ─► web:8000 (Django)
                 web ─► db (PostgreSQL 16), redis (канал-слой)
                 cleanup — раз в сутки удаляет старые игры и ничьи картинки
                 certbot — продление сертификата
```

## Файлы

| Файл | Что это |
|---|---|
| `Dockerfile` | образ приложения (Python 3.12, daphne, непривилегированный пользователь) |
| `docker-compose.yml` | все сервисы: web, cleanup, db, redis, nginx, certbot |
| `deploy/nginx/templates/default.conf.template` | конфиг nginx (домен подставляется из `DOMAIN`) |
| `deploy/nginx/templates/sofa-proxy.inc.template` | общие настройки проксирования в Django |
| `deploy/entrypoint.sh` | при старте контейнера: миграции и `collectstatic` |
| `deploy/healthcheck.py` | проверка здоровья контейнера (`/healthz/`) |
| `deploy/init-letsencrypt.sh` | первый выпуск HTTPS-сертификата |
| `deploy/backup.sh` | резервная копия базы и картинок |
| `.env.production.example` | образец настроек сервера → копируется в `.env` |
| `.dockerignore`, `.gitattributes` | что не попадает в образ; LF для скриптов |

## Что нужно

- VPS с Ubuntu 22.04/24.04: от 1 vCPU и 1–2 ГБ RAM (хватит на десятки одновременных игр).
- Домен, A-запись которого указывает на IP сервера.
- Открытые порты 80 и 443.
- SMTP-почта (Яндекс 360, Mail.ru для бизнеса, Unisender Go и т. п.) — без неё сайт не стартует в боевом режиме.

## Первый запуск

```bash
# 1. Docker
curl -fsSL https://get.docker.com | sh

# 2. Код
sudo mkdir -p /opt/sofa && sudo chown $USER /opt/sofa
git clone <адрес репозитория> /opt/sofa && cd /opt/sofa

# 3. Настройки
cp .env.production.example .env
nano .env        # DOMAIN, LETSENCRYPT_EMAIL, PUBLIC_BASE_URL, DJANGO_ALLOWED_HOSTS,
                 # DJANGO_SECRET_KEY, POSTGRES_PASSWORD, EMAIL_*, LEGAL_ENTITY, CONTACT_EMAIL
chmod 600 .env

# 4. Сборка и сертификат
docker compose build
chmod +x deploy/*.sh
./deploy/init-letsencrypt.sh          # STAGING=1 ./deploy/init-letsencrypt.sh — тестовый прогон

# 5. Запуск
docker compose up -d
docker compose ps                     # все сервисы healthy / running

# 6. Администратор
docker compose exec web python manage.py createsuperuser
```

Проверка: `https://ваш-домен/healthz/` → `{"status": "ok"}`.

## Обновление

```bash
cd /opt/sofa
./deploy/backup.sh
git pull
docker compose build web
docker compose up -d                  # миграции и статика применяются при старте web
docker compose restart nginx          # обязательно: см. ниже
```

`restart nginx` нужен после каждого обновления: nginx узнаёт адрес контейнера web только при старте, а у
пересозданного web он может смениться (тогда сайт отвечает 502). Заодно перечитываются шаблоны из
`deploy/nginx/templates/` — сам `up -d` их изменений не замечает.

Во время перезапуска web активные игры на несколько секунд теряют связь — телефоны переподключаются сами,
игроки сохраняют очки. Обновляйтесь, когда игр нет.

## Квизы из презентаций (.pptx)

Ведущие загружают презентацию сами: «Мои квизы» → «Из презентации .pptx» (`/quizzes/import/`), до 100 МБ.
Для этого адреса nginx пропускает тело запроса до 105 МБ (для остальных — 60 МБ).

Загрузить файл с сервера в обход сайта (например, для другого ведущего):

```bash
docker compose cp quiz.pptx web:/tmp/quiz.pptx
docker compose exec web python manage.py import_pptx /tmp/quiz.pptx --owner <логин> --title "Название" --dry-run
docker compose exec web python manage.py import_pptx /tmp/quiz.pptx --owner <логин> --title "Название"
docker compose exec web rm /tmp/quiz.pptx
```

## Резервные копии

```bash
./deploy/backup.sh                    # backups/db-*.dump и backups/media-*.tar.gz, хранятся 14 последних
crontab -e                            # каждую ночь в 4:00:
# 0 4 * * * cd /opt/sofa && ./deploy/backup.sh >> backups/backup.log 2>&1
```

Копируйте папку `backups/` за пределы сервера (S3-совместимое хранилище, другой VPS) — копия на том же
диске не спасёт при потере сервера.

## Полезные команды

```bash
docker compose logs -f web            # журнал приложения
docker compose logs -f nginx
docker compose exec web python manage.py monitoring_test   # проверить Sentry и письма об ошибках
docker compose exec db psql -U sofa sofa
docker compose restart web
```

## Важно

- **Один экземпляр web.** Таймеры вопросов и лимиты по IP хранятся в памяти процесса, поэтому
  `docker compose up --scale web=2` ломает игры. Для роста — сначала вертикально (больше CPU/RAM).
- **HSTS.** Начните с `DJANGO_HSTS_SECONDS=3600`; через неделю без проблем поставьте `31536000`.
- **Cloudflare / другой прокси перед nginx.** nginx берёт IP клиента из соединения. За CDN все игроки
  будут «с одного IP» и упрутся в лимиты — нужно настроить `set_real_ip_from` + `real_ip_header`.
- **Мониторинг.** Подключите `SENTRY_DSN` и внешний пинг `/healthz/` (UptimeRobot, Better Stack).
