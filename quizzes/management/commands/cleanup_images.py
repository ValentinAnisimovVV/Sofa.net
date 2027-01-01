from django.core.management.base import BaseCommand

from quizzes.images import unused_images
from quizzes.models import Question


class Command(BaseCommand):
    help = 'Удаляет файлы картинок, на которые не ссылается ни один вопрос (остались от удалённых квизов).'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Только показать, что будет удалено')

    def handle(self, *args, dry_run=False, **options):
        storage = Question._meta.get_field('image').storage
        names = unused_images()
        for name in names:
            if dry_run:
                self.stdout.write(name)
            else:
                storage.delete(name)
        self.stdout.write(f"{'Будет удалено' if dry_run else 'Удалено'} картинок: {len(names)}")
