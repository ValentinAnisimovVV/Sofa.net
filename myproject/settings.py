"""
Django settings for myproject project.

Настройки берутся из переменных окружения и файла .env в корне проекта (см. .env.example).
Основные:
  DJANGO_DEBUG=0            боевой режим (тогда обязательны DJANGO_SECRET_KEY и DJANGO_ALLOWED_HOSTS)
  PUBLIC_BASE_URL=...       адрес, который увидят телефоны (для QR-кода)
  REDIS_URL=...             канал-слой Redis; без него — в памяти одного процесса
  DATABASE_URL=postgres://… PostgreSQL вместо SQLite
  DJANGO_HTTPS=1            HTTPS: редирект на SSL, защищённые cookie, HSTS
"""

import os
from pathlib import Path
from urllib.parse import unquote, urlparse

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv(path):
    """Минимальный разбор .env (KEY=VALUE). Уже заданные переменные окружения не перезаписываются."""
    if not path.exists():
        return
    for line in path.read_text(encoding='utf-8-sig').splitlines():
        line = line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, value = line.split('=', 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(BASE_DIR / '.env')


def _env_list(name):
    return [item.strip() for item in os.environ.get(name, '').split(',') if item.strip()]


def _env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        raise ImproperlyConfigured(f'{name} должно быть числом')


DEBUG = os.environ.get('DJANGO_DEBUG', '1') == '1'

# Запасной ключ только для разработки. В боевом режиме ключ обязателен.
SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY') or ('django-insecure-dev-only-key' if DEBUG else '')
if not SECRET_KEY:
    raise ImproperlyConfigured('Задайте DJANGO_SECRET_KEY при DJANGO_DEBUG=0')

# В режиме разработки разрешаем любой хост, чтобы телефоны в локальной сети могли открыть игру.
ALLOWED_HOSTS = _env_list('DJANGO_ALLOWED_HOSTS') or (['*'] if DEBUG else [])
if not DEBUG and not ALLOWED_HOSTS:
    raise ImproperlyConfigured('Задайте DJANGO_ALLOWED_HOSTS при DJANGO_DEBUG=0')

PUBLIC_BASE_URL = os.environ.get('PUBLIC_BASE_URL', '').rstrip('/')


# Application definition

INSTALLED_APPS = [
    'daphne',              # должен быть выше staticfiles
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'channels',
    'quizzes',
    'game',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'myproject.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'myproject.wsgi.application'
ASGI_APPLICATION = 'myproject.asgi.application'


REDIS_URL = os.environ.get('REDIS_URL', '')

if REDIS_URL:
    CHANNEL_LAYERS = {
        'default': {
            'BACKEND': 'channels_redis.core.RedisChannelLayer',
            'CONFIG': {'hosts': [REDIS_URL]},
        },
    }
else:
    CHANNEL_LAYERS = {
        'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'},
    }


# Database
# https://docs.djangoproject.com/en/5.2/ref/settings/#databases

def _database_from_url(url):
    parsed = urlparse(url)
    if parsed.scheme not in ('postgres', 'postgresql'):
        raise ImproperlyConfigured('DATABASE_URL поддерживает только postgres://')
    return {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': parsed.path.lstrip('/'),
        'USER': unquote(parsed.username or ''),
        'PASSWORD': unquote(parsed.password or ''),
        'HOST': parsed.hostname or '',
        'PORT': str(parsed.port or ''),
    }


if os.environ.get('DATABASE_URL'):
    DATABASES = {'default': _database_from_url(os.environ['DATABASE_URL'])}
else:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': os.environ.get('DJANGO_DB_PATH') or BASE_DIR / 'db.sqlite3',
            'OPTIONS': {
                # Много игроков пишут в базу одновременно: транзакция сразу берёт блокировку записи
                # (без «database is locked» при повышении блокировки), WAL не блокирует чтение.
                'timeout': 20,
                'transaction_mode': 'IMMEDIATE',
                'init_command': 'PRAGMA journal_mode=WAL;',
            },
        }
    }


# Password validation
# https://docs.djangoproject.com/en/5.2/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]


# Internationalization
# https://docs.djangoproject.com/en/5.2/topics/i18n/

LANGUAGE_CODE = 'ru'

TIME_ZONE = os.environ.get('DJANGO_TIME_ZONE', 'UTC')

USE_I18N = True

USE_TZ = True


# Static and media files
# https://docs.djangoproject.com/en/5.2/howto/static-files/

STATIC_URL = 'static/'

STATICFILES_DIRS = [
    BASE_DIR / 'static',
]

MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'


# Авторизация ведущего
LOGIN_URL = 'login'
LOGIN_REDIRECT_URL = '/quizzes/'
LOGOUT_REDIRECT_URL = '/'


# Защита при работе по HTTPS (DJANGO_HTTPS=1)
if os.environ.get('DJANGO_HTTPS', '0') == '1':
    SECURE_SSL_REDIRECT = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = _env_int('DJANGO_HSTS_SECONDS', 3600)
    if os.environ.get('DJANGO_BEHIND_PROXY', '0') == '1':
        SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')


# Лимиты игры и защита WebSocket от флуда
GAME_MAX_PLAYERS = _env_int('GAME_MAX_PLAYERS', 100)       # игроков в одной игре
GAME_WS_BURST = 15                                         # сообщений подряд без ограничения
GAME_WS_RATE = 5                                           # затем — сообщений в секунду
GAME_WS_MAX_MESSAGE = 2048                                 # максимальный размер сообщения, символов
GAME_WS_MAX_VIOLATIONS = 100                               # после стольких нарушений соединение закрывается
GAME_WS_CONNECTS_PER_MINUTE = 120                          # подключений с одного IP в минуту
GAME_WS_FAILED_LOOKUPS_PER_MINUTE = 10                     # неверных кодов комнаты с одного IP в минуту


# Default primary key field type
# https://docs.djangoproject.com/en/5.2/ref/settings/#default-auto-field

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
