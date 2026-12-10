# Sofa.net — образ приложения (Django + Channels на daphne).
# Сборка: docker compose build   (см. docker-compose.yml и DEPLOY.md)

FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Зависимости ставим отдельным слоем: при правке кода они не пересобираются.
COPY requirements.txt .
RUN pip install -r requirements.txt

# Непривилегированный пользователь. Папки для томов создаём заранее с нужным владельцем,
# иначе Docker создаст их от root и приложение не сможет записать картинки и журналы.
RUN useradd --create-home --uid 1000 app \
    && mkdir -p /app/staticfiles /app/media /app/logs \
    && chown -R app:app /app

COPY --chown=app:app . .
# Убираем CR на случай, если файлы прошли через Windows с CRLF.
RUN sed -i 's/\r$//' /app/deploy/*.sh && chmod +x /app/deploy/*.sh

USER app

ENV DJANGO_DEBUG=0 \
    DJANGO_STATIC_ROOT=/app/staticfiles \
    DJANGO_MEDIA_ROOT=/app/media \
    LOG_DIR=/app/logs

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD ["python", "/app/deploy/healthcheck.py"]

ENTRYPOINT ["/app/deploy/entrypoint.sh"]
# --proxy-headers: реальный IP клиента берётся из X-Forwarded-For, который выставляет nginx
# (нужен для лимитов по IP). Один процесс: таймеры вопросов живут в его памяти.
CMD ["daphne", "--bind", "0.0.0.0", "--port", "8000", "--proxy-headers", \
     "--http-timeout", "60", "myproject.asgi:application"]
