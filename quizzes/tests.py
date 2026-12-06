from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase

from .models import Question, Quiz, Round, normalize_answer


class NormalizeAnswerTests(SimpleTestCase):
    def test_case_yo_punctuation_and_spaces_ignored(self):
        self.assertEqual(normalize_answer('  Ёлка!  '), normalize_answer('елка'))
        self.assertEqual(normalize_answer('Новый   год.'), 'новый год')

    def test_emoji_is_kept(self):
        self.assertEqual(normalize_answer('🍕🍔'), '🍕🍔')
        self.assertNotEqual(normalize_answer('🍕'), normalize_answer('🍔'))

    def test_empty(self):
        self.assertEqual(normalize_answer(None), '')
        self.assertEqual(normalize_answer('  !!  '), '')


class QuestionAcceptsTests(TestCase):
    def setUp(self):
        user = User.objects.create_user('author', password='x')
        quiz = Quiz.objects.create(title='Квиз', author=user)
        self.round = Round.objects.create(quiz=quiz, round_type='sync', title='Текст', points=50, time_limit=20)
        self.question = Question.objects.create(
            round=self.round,
            order=1,
            text='Какое дерево ставят на Новый год?',
            correct_answer='Ёлка',
            acceptable_answers=['новогодняя ёлка'],
        )

    def test_accepts_correct_and_variants(self):
        self.assertTrue(self.question.accepts('елка'))
        self.assertTrue(self.question.accepts('  НОВОГОДНЯЯ  Ёлка! '))

    def test_rejects_wrong_and_empty(self):
        self.assertFalse(self.question.accepts('сосна'))
        self.assertFalse(self.question.accepts('   '))

    def test_effective_values_fall_back_to_round(self):
        self.assertEqual(self.question.effective_points, 50)
        self.assertEqual(self.question.effective_time_limit, 20)
        self.question.points = 75
        self.assertEqual(self.question.effective_points, 75)
