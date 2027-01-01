import os
import shutil
import tempfile
import time
from io import StringIO
from pathlib import Path

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.db import transaction
from django.test import TestCase, override_settings

from .models import Question, Quiz, Round


class ImageCleanupTests(TestCase):
    """Файлы картинок удаляются вместе с вопросами, но не раньше, чем перестанут быть нужны."""

    def setUp(self):
        self.media = tempfile.mkdtemp(prefix='sofa-test-images-')
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)
        settings_override = override_settings(MEDIA_ROOT=self.media)
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        self.host = User.objects.create_user('host', password='x')
        self.quiz = Quiz.objects.create(title='Q', author=self.host)
        round_ = Round.objects.create(quiz=self.quiz, title='R', order=1)
        self.question = Question(round=round_, order=1, text='?')
        self.question.image.save('pic.png', ContentFile(b'one'))
        self.path = Path(self.question.image.path)

    def test_deleting_quiz_removes_file(self):
        self.client.force_login(self.host)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(f'/quizzes/{self.quiz.pk}/delete/')
        self.assertFalse(Quiz.objects.exists())
        self.assertFalse(self.path.exists())

    def test_deleting_account_removes_file(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.host.delete()
        self.assertFalse(self.path.exists())

    def test_file_shared_with_copy_survives_until_copy_is_deleted(self):
        self.client.force_login(self.host)
        self.client.post(f'/quizzes/{self.quiz.pk}/copy/')
        copy = Quiz.objects.exclude(pk=self.quiz.pk).get()
        with self.captureOnCommitCallbacks(execute=True):
            self.quiz.delete()
        self.assertTrue(self.path.exists())
        with self.captureOnCommitCallbacks(execute=True):
            copy.delete()
        self.assertFalse(self.path.exists())

    def test_replaced_image_is_removed_and_new_one_kept(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.question.image.save('new.png', ContentFile(b'two'))
        self.assertFalse(self.path.exists())
        self.assertTrue(Path(self.question.image.path).exists())

    def test_saving_text_keeps_image(self):
        self.question.text = 'Другой текст'
        with self.captureOnCommitCallbacks(execute=True):
            self.question.save()
        self.assertTrue(self.path.exists())

    def test_rollback_keeps_file(self):
        with self.captureOnCommitCallbacks(execute=True):
            with self.assertRaises(RuntimeError), transaction.atomic():
                self.quiz.delete()
                raise RuntimeError
        self.assertTrue(self.path.exists())

    def test_command_removes_only_old_unused_files(self):
        folder = self.path.parent
        old, fresh = folder / 'old.png', folder / 'fresh.png'
        for file in (old, fresh):
            file.write_bytes(b'x')
        two_days_ago = time.time() - 2 * 86400
        for file in (old, self.path):
            os.utime(file, (two_days_ago, two_days_ago))
        call_command('cleanup_images', dry_run=True, stdout=StringIO())
        self.assertTrue(old.exists())
        call_command('cleanup_images', stdout=StringIO())
        self.assertFalse(old.exists())
        self.assertTrue(fresh.exists())
        self.assertTrue(self.path.exists())
