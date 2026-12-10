from django.contrib.auth.models import Permission, User
from django.core import mail
from django.test import TestCase

from .models import REPORTS_TO_HIDE, Question, Quiz, QuizReport, Round
from .test_editor import round_data


class ModerationTests(TestCase):
    def setUp(self):
        self.author = User.objects.create_user('author', email='author@example.com', password='x')
        self.guest = User.objects.create_user('guest', password='x')
        self.moderator = User.objects.create_user('mod', password='x')
        self.moderator.user_permissions.add(Permission.objects.get(codename='moderate_quiz'))
        self.quiz = Quiz.objects.create(title='Публичный', author=self.author, is_public=True)
        self.round = Round.objects.create(quiz=self.quiz, title='Р', round_type='sync', order=1)
        self.question = Question.objects.create(round=self.round, order=1, text='2+2?', correct_answer='4')

    def as_user(self, user):
        self.client.force_login(user)

    def decide(self, action, note=''):
        self.as_user(self.moderator)
        return self.client.post(f'/moderation/{self.quiz.id}/', {
            'action': action, 'note': note, 'fingerprint': self.quiz.content_fingerprint(),
        })

    def visible_to_guest(self):
        self.as_user(self.guest)
        return f'/quizzes/{self.quiz.id}/copy/' in self.client.get('/quizzes/').content.decode()

    # --- видимость ---

    def test_new_public_quiz_is_hidden_until_approved(self):
        self.assertEqual(self.quiz.moderation, Quiz.Moderation.PENDING)
        self.assertFalse(self.visible_to_guest())
        self.as_user(self.guest)
        self.assertEqual(self.client.post('/api/sessions/', {'quiz_id': self.quiz.id}).status_code, 404)
        self.assertEqual(self.client.post(f'/quizzes/{self.quiz.id}/copy/').status_code, 404)

    def test_author_can_play_own_quiz_while_pending(self):
        self.as_user(self.author)
        page = self.client.get('/quizzes/')
        self.assertContains(page, 'на проверке')
        self.assertEqual(self.client.post('/api/sessions/', {'quiz_id': self.quiz.id}).status_code, 302)

    def test_approve_publishes_and_notifies_author(self):
        response = self.decide('approve')
        self.assertRedirects(response, '/moderation/')
        self.quiz.refresh_from_db()
        self.assertEqual(self.quiz.moderation, Quiz.Moderation.APPROVED)
        self.assertEqual(self.quiz.moderated_by, self.moderator)
        self.assertTrue(self.visible_to_guest())
        self.assertEqual(mail.outbox[0].to, ['author@example.com'])
        self.assertIn('опубликован', mail.outbox[0].subject)

    def test_reject_requires_note_and_shows_it_to_author(self):
        self.decide('reject')
        self.quiz.refresh_from_db()
        self.assertEqual(self.quiz.moderation, Quiz.Moderation.PENDING)

        self.decide('reject', 'Уберите оскорбление во втором вопросе')
        self.quiz.refresh_from_db()
        self.assertEqual(self.quiz.moderation, Quiz.Moderation.REJECTED)
        self.assertFalse(self.visible_to_guest())
        self.assertIn('Уберите оскорбление', mail.outbox[0].body)
        self.as_user(self.author)
        self.assertContains(self.client.get(f'/quizzes/{self.quiz.id}/edit/'), 'Уберите оскорбление')

    def test_edit_after_approval_sends_quiz_back_to_review(self):
        self.decide('approve')
        self.as_user(self.author)
        response = self.client.post(f'/rounds/{self.round.id}/edit/', round_data(
            title='Р', existing=1, questions=[{
                'id': str(self.question.id), 'round': str(self.round.id),
                'text': 'Теперь тут что-то плохое', 'correct_answer': '4', 'ORDER': '1'}],
        ), follow=True)
        self.assertContains(response, 'отправлен на проверку')
        self.quiz.refresh_from_db()
        self.assertEqual(self.quiz.moderation, Quiz.Moderation.PENDING)
        self.assertFalse(self.visible_to_guest())

    def test_saving_round_without_changes_keeps_approval(self):
        self.decide('approve')
        self.as_user(self.author)
        self.client.post(f'/rounds/{self.round.id}/edit/', round_data(
            title='Р', existing=1, questions=[{
                'id': str(self.question.id), 'round': str(self.round.id),
                'text': '2+2?', 'correct_answer': '4', 'ORDER': '1'}],
        ))
        self.quiz.refresh_from_db()
        self.assertEqual(self.quiz.moderation, Quiz.Moderation.APPROVED)

    def test_renaming_quiz_sends_back_to_review(self):
        self.decide('approve')
        self.as_user(self.author)
        self.client.post(f'/quizzes/{self.quiz.id}/edit/', {'title': 'Новое имя', 'is_public': 'on'})
        self.quiz.refresh_from_db()
        self.assertEqual(self.quiz.moderation, Quiz.Moderation.PENDING)

    def test_stale_review_is_refused(self):
        self.as_user(self.moderator)
        old_fingerprint = self.quiz.content_fingerprint()
        Question.objects.filter(pk=self.question.pk).update(text='Подменили после открытия страницы')
        response = self.client.post(f'/moderation/{self.quiz.id}/', {
            'action': 'approve', 'note': '', 'fingerprint': old_fingerprint}, follow=True)
        self.assertContains(response, 'изменил квиз')
        self.quiz.refresh_from_db()
        self.assertEqual(self.quiz.moderation, Quiz.Moderation.PENDING)

    # --- доступ к модерации ---

    def test_only_moderators_see_queue(self):
        self.as_user(self.guest)
        self.assertEqual(self.client.get('/moderation/').status_code, 403)
        self.assertEqual(self.client.get(f'/moderation/{self.quiz.id}/').status_code, 403)
        self.assertNotContains(self.client.get('/quizzes/'), '/moderation/')
        self.as_user(self.moderator)
        queue = self.client.get('/moderation/')
        self.assertContains(queue, 'Публичный')
        self.assertContains(self.client.get('/quizzes/'), '/moderation/')
        review = self.client.get(f'/moderation/{self.quiz.id}/')
        self.assertContains(review, '2+2?')
        self.assertContains(review, 'Одобрить')

    def test_superuser_is_moderator(self):
        boss = User.objects.create_superuser('boss', password='x')
        self.as_user(boss)
        self.assertEqual(self.client.get('/moderation/').status_code, 200)

    def test_private_quizzes_are_not_in_queue(self):
        Quiz.objects.create(title='Секретный', author=self.author)
        self.as_user(self.moderator)
        self.assertNotContains(self.client.get('/moderation/'), 'Секретный')

    # --- жалобы ---

    def test_report_and_auto_hide_after_threshold(self):
        self.decide('approve')
        reporters = [User.objects.create_user(f'r{i}', password='x') for i in range(REPORTS_TO_HIDE)]
        for i, user in enumerate(reporters):
            self.as_user(user)
            response = self.client.post(f'/quizzes/{self.quiz.id}/report/', {'reason': 'offensive', 'comment': 'фу'})
            self.assertRedirects(response, '/quizzes/')
            self.quiz.refresh_from_db()
            expected = Quiz.Moderation.PENDING if i == REPORTS_TO_HIDE - 1 else Quiz.Moderation.APPROVED
            self.assertEqual(self.quiz.moderation, expected)
        self.assertFalse(self.visible_to_guest())
        # Решение модератора закрывает жалобы.
        self.decide('approve')
        self.assertFalse(QuizReport.objects.filter(resolved=False).exists())
        self.assertTrue(self.visible_to_guest())

    def test_one_report_per_user(self):
        self.decide('approve')
        self.as_user(self.guest)
        for _ in range(3):
            self.client.post(f'/quizzes/{self.quiz.id}/report/', {'reason': 'spam'})
        self.assertEqual(QuizReport.objects.count(), 1)
        self.quiz.refresh_from_db()
        self.assertEqual(self.quiz.moderation, Quiz.Moderation.APPROVED)

    def test_cannot_report_own_or_unpublished_quiz(self):
        self.as_user(self.guest)
        self.assertEqual(self.client.get(f'/quizzes/{self.quiz.id}/report/').status_code, 404)  # ещё не одобрен
        self.decide('approve')
        self.as_user(self.author)
        self.assertEqual(self.client.get(f'/quizzes/{self.quiz.id}/report/').status_code, 404)

    def test_report_requires_reason(self):
        self.decide('approve')
        self.as_user(self.guest)
        response = self.client.post(f'/quizzes/{self.quiz.id}/report/', {'reason': ''})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(QuizReport.objects.exists())
