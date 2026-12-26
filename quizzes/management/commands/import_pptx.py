from pathlib import Path

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError

from quizzes.pptx_import import PptxImportError, check_limits, import_quiz, parse_presentation


class Command(BaseCommand):
    help = 'Создаёт квиз из презентации PowerPoint (.pptx): раунды, вопросы, ответы и картинки.'

    def add_arguments(self, parser):
        parser.add_argument('path', help='Файл .pptx')
        parser.add_argument('--owner', required=True, help='Логин ведущего, которому достанется квиз')
        parser.add_argument('--title', help='Название квиза (по умолчанию — имя файла)')
        parser.add_argument('--christmas', action='store_true', help='Включить новогоднее оформление')
        parser.add_argument('--dry-run', action='store_true', help='Только показать, что будет создано')

    def handle(self, *args, path, owner, title=None, christmas=False, dry_run=False, **options):
        file = Path(path)
        if not file.is_file():
            raise CommandError(f'Файл не найден: {file}')
        try:
            author = User.objects.get(username=owner)
        except User.DoesNotExist:
            raise CommandError(f'Нет пользователя «{owner}»')

        try:
            rounds, warnings = parse_presentation(file)
            check_limits(rounds)
            for r in rounds:
                kind = 'текстовый ответ' if r.is_true_false else 'кнопка'
                with_images = sum(1 for q in r.questions if q.image)
                self.stdout.write(f'Раунд «{r.title}»: {len(r.questions)} вопр., {kind}, картинок {with_images}')
            if dry_run:
                for w in warnings:
                    self.stdout.write(self.style.WARNING(w))
                return
            quiz, warnings = import_quiz(file, author, title or file.stem, rounds, warnings,
                                         christmas=christmas)
        except PptxImportError as exc:
            raise CommandError(str(exc))
        for w in warnings:
            self.stdout.write(self.style.WARNING(w))
        self.stdout.write(self.style.SUCCESS(f'Создан квиз «{quiz.title}» (id {quiz.pk}), '
                                             f'редактор: {quiz.get_edit_url()}'))
