"""Мониторинг: отправка ошибок в Sentry и журналы. Загружается из settings.py,
поэтому здесь нельзя импортировать модели, django.db и django.http (проверка доступности — в health.py).

Sentry включается переменной SENTRY_DSN. Без неё ошибки пишутся в журнал (консоль и файл)
и, если задан DJANGO_ADMINS, уходят письмом администраторам.

Личные данные в Sentry не отправляются: почта и имя пользователя, тела запросов (там ответы
игроков и пароли), cookie, IP-адреса. Отправляются стек вызова, адрес страницы и тип ошибки.
"""
import logging
import os

# Шумные ошибки, которые ничего не говорят о работе сайта.
IGNORED_LOGGERS = (
    'django.security.DisallowedHost',  # боты стучатся с чужим Host
)
# Переменные стека с такими именами заменяются на [Filtered].
PRIVATE_VARIABLE_TERMS = ['email', 'nickname', 'answer', 'text', 'comment', 'note', 'username', 'ip']


def scrub_event(event, hint):
    """Последний рубеж: убираем всё, что может указать на человека."""
    event.pop('user', None)
    request = event.get('request')
    if isinstance(request, dict):
        request.pop('cookies', None)
        request.pop('data', None)
        env = request.get('env')
        if isinstance(env, dict):
            env.pop('REMOTE_ADDR', None)
        headers = request.get('headers')
        if isinstance(headers, dict):
            for name in list(headers):
                if name.lower() in ('cookie', 'x-forwarded-for', 'x-real-ip', 'forwarded'):
                    headers[name] = '[Filtered]'
    return event


def init_sentry(dsn, *, environment, release='', traces_sample_rate=0.0):
    """Подключает Sentry. Вызывается из settings.py, только если задан SENTRY_DSN."""
    import sentry_sdk
    from sentry_sdk.integrations.django import DjangoIntegration
    from sentry_sdk.integrations.logging import LoggingIntegration, ignore_logger

    for name in IGNORED_LOGGERS:
        ignore_logger(name)

    sentry_sdk.init(
        dsn=dsn,
        environment=environment,
        release=release or None,
        integrations=[
            DjangoIntegration(),
            # logger.error/exception → событие в Sentry (так ловятся ошибки WebSocket-обработчиков),
            # logger.info и выше → «хлебные крошки» к событию.
            LoggingIntegration(level=logging.INFO, event_level=logging.ERROR),
        ],
        traces_sample_rate=traces_sample_rate,
        data_collection={
            'user_info': False,
            'http_bodies': [],
            'cookies': {'mode': 'off'},
            'http_headers': {'request': {'mode': 'denylist',
                                         'terms': ['cookie', 'forwarded', 'real-ip']}},
            'stack_frame_variables': {'mode': 'denylist', 'terms': PRIVATE_VARIABLE_TERMS},
        },
        before_send=scrub_event,
    )


def build_logging(log_dir='', admins=False, debug=True):
    """Настройки журналов Django (LOGGING)."""
    handlers = {
        'console': {
            'class': 'logging.StreamHandler',
            'formatter': 'plain',
        },
    }
    root_handlers = ['console']
    if log_dir:
        os.makedirs(log_dir, exist_ok=True)
        handlers['file'] = {
            'class': 'logging.handlers.RotatingFileHandler',
            'filename': os.path.join(log_dir, 'sofa.log'),
            'maxBytes': 10 * 1024 * 1024,   # 10 МБ, храним 5 файлов
            'backupCount': 5,
            'encoding': 'utf-8',
            'formatter': 'plain',
        }
        root_handlers.append('file')
    request_handlers = list(root_handlers)
    if admins and not debug:
        handlers['mail_admins'] = {
            'class': 'django.utils.log.AdminEmailHandler',
            'level': 'ERROR',
            'include_html': False,
        }
        request_handlers.append('mail_admins')

    return {
        'version': 1,
        'disable_existing_loggers': False,
        'formatters': {
            'plain': {'format': '{asctime} {levelname} {name}: {message}', 'style': '{'},
        },
        'handlers': handlers,
        'root': {'handlers': root_handlers, 'level': 'INFO'},
        'loggers': {
            'django': {'level': 'INFO', 'propagate': True},
            # Ошибки 500 — администраторам на почту (если не подключён Sentry, это главный сигнал).
            'django.request': {'handlers': request_handlers, 'level': 'ERROR', 'propagate': False},
            'django.security.DisallowedHost': {'handlers': [], 'propagate': False},
            # Каждый HTTP-запрос daphne пишет в INFO — это шум.
            'daphne': {'level': 'WARNING'},
            'django.channels.server': {'level': 'WARNING'},
        },
    }

