from django.core.management.base import BaseCommand

from game import services


class Command(BaseCommand):
    help = 'Удаляет старые игры: завершённые давно и брошенные (так и не завершённые).'

    def add_arguments(self, parser):
        parser.add_argument('--finished-days', type=int, default=7,
                            help='Удалять завершённые игры старше N дней (по умолчанию 7)')
        parser.add_argument('--stale-hours', type=int, default=24,
                            help='Удалять незавершённые игры старше N часов (по умолчанию 24)')

    def handle(self, *args, **options):
        result = services.cleanup_sessions(
            finished_days=options['finished_days'],
            stale_hours=options['stale_hours'],
        )
        self.stdout.write(
            f"Удалено игр: завершённых {result['finished']}, брошенных {result['abandoned']}"
        )
