from django.apps import AppConfig


class QuizzesConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'quizzes'
    verbose_name = 'Квизы'

    def ready(self):
        from . import images  # noqa: F401 — подключает удаление файлов картинок
