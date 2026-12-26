import io
import shutil
import tempfile

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from PIL import Image

from game import services

from .models import Question, Quiz, Round

MEDIA = tempfile.mkdtemp(prefix='sofa-test-media-')


def round_data(title='Разминка', round_type='sync', questions=(), existing=0, **extra):
    """POST-данные страницы раунда: поля раунда + набор вопросов (formset с префиксом q)."""
    data = {
        'round-title': title,
        'round-round_type': round_type,
        'round-time_limit': '30',
        'round-points': '100',
        'q-TOTAL_FORMS': str(len(questions)),
        'q-INITIAL_FORMS': str(existing),
        'q-MIN_NUM_FORMS': '0',
        'q-MAX_NUM_FORMS': '1000',
    }
    for i, question in enumerate(questions):
        for key, value in question.items():
            data[f'q-{i}-{key}'] = value
    data.update(extra)
    return data


def png_file(name='pic.png'):
    buf = io.BytesIO()
    Image.new('RGB', (4, 4), 'yellow').save(buf, format='PNG')
    return SimpleUploadedFile(name, buf.getvalue(), content_type='image/png')


@override_settings(MEDIA_ROOT=MEDIA)
class QuizEditorTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        self.host = User.objects.create_user('host', password='x')
        self.other = User.objects.create_user('other', password='x')
        self.client.force_login(self.host)

    def make_quiz(self, author=None, **kwargs):
        if kwargs.get('is_public'):
            kwargs.setdefault('moderation', Quiz.Moderation.APPROVED)
        quiz = Quiz.objects.create(title='Мой квиз', author=author or self.host, **kwargs)
        round_ = Round.objects.create(quiz=quiz, title='Синхрон', round_type='sync', order=1)
        Question.objects.create(round=round_, order=1, text='2+2?', correct_answer='4')
        return quiz, round_

    # --- квиз ---

    def test_anonymous_is_sent_to_login(self):
        self.client.logout()
        response = self.client.get('/quizzes/new/')
        self.assertTrue(response['Location'].startswith('/accounts/login/'))

    def test_create_quiz_then_redirect_to_first_round(self):
        response = self.client.post('/quizzes/new/', {'title': 'Новогодний', 'description': ''})
        quiz = Quiz.objects.get(title='Новогодний')
        self.assertEqual(quiz.author, self.host)
        self.assertFalse(quiz.is_public)
        self.assertRedirects(response, f'/quizzes/{quiz.id}/rounds/new/')

    def test_title_is_required(self):
        response = self.client.post('/quizzes/new/', {'title': ''})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Quiz.objects.exists())

    def test_edit_page_and_settings_save(self):
        quiz, _ = self.make_quiz()
        page = self.client.get(f'/quizzes/{quiz.id}/edit/')
        self.assertContains(page, 'Синхрон')
        self.assertContains(page, 'квиз можно запускать')
        self.client.post(f'/quizzes/{quiz.id}/edit/', {'title': 'Другое имя', 'is_public': 'on'})
        quiz.refresh_from_db()
        self.assertEqual(quiz.title, 'Другое имя')
        self.assertTrue(quiz.is_public)

    def test_foreign_quiz_cannot_be_edited_or_deleted(self):
        quiz, round_ = self.make_quiz(author=self.other, is_public=True)
        for url in (f'/quizzes/{quiz.id}/edit/', f'/quizzes/{quiz.id}/delete/',
                    f'/quizzes/{quiz.id}/rounds/new/', f'/rounds/{round_.id}/edit/',
                    f'/rounds/{round_.id}/delete/'):
            self.assertEqual(self.client.get(url).status_code, 404, url)
            self.assertEqual(self.client.post(url, {}).status_code, 404, url)
        self.assertTrue(Quiz.objects.filter(pk=quiz.pk).exists())

    def test_delete_quiz_after_confirmation(self):
        quiz, _ = self.make_quiz()
        self.assertContains(self.client.get(f'/quizzes/{quiz.id}/delete/'), 'Да, удалить')
        self.assertRedirects(self.client.post(f'/quizzes/{quiz.id}/delete/'), '/quizzes/')
        self.assertFalse(Quiz.objects.filter(pk=quiz.pk).exists())

    def test_copy_public_quiz(self):
        quiz, _ = self.make_quiz(author=self.other, is_public=True)
        response = self.client.post(f'/quizzes/{quiz.id}/copy/')
        copy = Quiz.objects.get(author=self.host)
        self.assertRedirects(response, f'/quizzes/{copy.id}/edit/')
        self.assertEqual(copy.rounds.count(), 1)
        self.assertEqual(Question.objects.filter(round__quiz=copy).count(), 1)
        self.assertFalse(copy.is_public)
        self.assertEqual(Question.objects.filter(round__quiz=quiz).count(), 1)  # оригинал не тронут

    def test_private_foreign_quiz_cannot_be_copied(self):
        quiz, _ = self.make_quiz(author=self.other)
        self.assertEqual(self.client.post(f'/quizzes/{quiz.id}/copy/').status_code, 404)

    def test_quiz_list_offers_edit_and_copy(self):
        mine, _ = self.make_quiz()
        public, _ = self.make_quiz(author=self.other, is_public=True)
        page = self.client.get('/quizzes/')
        self.assertContains(page, f'/quizzes/{mine.id}/edit/')
        self.assertContains(page, f'/quizzes/{public.id}/copy/')
        self.assertNotContains(page, f'/quizzes/{public.id}/edit/')
        self.assertContains(page, '/quizzes/new/')

    # --- раунды и вопросы ---

    def test_create_round_with_questions_skips_blank_forms(self):
        quiz = Quiz.objects.create(title='Q', author=self.host)
        data = round_data(questions=[
            {'text': 'Столица Франции?', 'correct_answer': 'Париж', 'acceptable_answers': 'paris\n Париж \n'},
            {'text': 'Сколько лап у кошки?', 'correct_answer': '4', 'points': '50'},
            {'text': ''},
        ])
        response = self.client.post(f'/quizzes/{quiz.id}/rounds/new/', data)
        self.assertRedirects(response, f'/quizzes/{quiz.id}/edit/')
        round_ = quiz.rounds.get()
        self.assertEqual(round_.order, 1)
        questions = list(round_.questions.all())
        self.assertEqual([q.order for q in questions], [1, 2])
        self.assertEqual(questions[0].acceptable_answers, ['paris', 'Париж'])
        self.assertEqual(questions[1].effective_points, 50)
        self.assertEqual(quiz.validation_problems(), [])

    def test_text_round_requires_answer(self):
        quiz = Quiz.objects.create(title='Q', author=self.host)
        response = self.client.post(f'/quizzes/{quiz.id}/rounds/new/',
                                    round_data(questions=[{'text': 'Без ответа'}]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'укажите правильный ответ')
        self.assertFalse(quiz.rounds.exists())

    def test_buzzer_round_does_not_require_answer(self):
        quiz = Quiz.objects.create(title='Q', author=self.host)
        self.client.post(f'/quizzes/{quiz.id}/rounds/new/',
                         round_data(round_type='buzzer', questions=[{'text': 'Кто первый?'}]))
        self.assertEqual(Question.objects.filter(round__quiz=quiz).count(), 1)

    def test_switching_buzzer_to_text_checks_existing_questions(self):
        quiz = Quiz.objects.create(title='Q', author=self.host)
        round_ = Round.objects.create(quiz=quiz, title='Кнопка', round_type='buzzer', order=1)
        question = Question.objects.create(round=round_, order=1, text='Без ответа')
        response = self.client.post(f'/rounds/{round_.id}/edit/', round_data(
            title='Кнопка', round_type='sync', existing=1,
            questions=[{'id': str(question.id), 'round': str(round_.id), 'text': 'Без ответа', 'ORDER': '1'}],
        ))
        self.assertContains(response, 'укажите правильный ответ')
        round_.refresh_from_db()
        self.assertEqual(round_.round_type, 'buzzer')

    def test_edit_delete_and_reorder_questions(self):
        quiz, round_ = self.make_quiz()
        first = round_.questions.get()
        second = Question.objects.create(round=round_, order=2, text='3+3?', correct_answer='6')
        third = Question.objects.create(round=round_, order=3, text='Удалить меня', correct_answer='x')
        q = lambda obj, order, **kw: {'id': str(obj.id), 'round': str(round_.id), 'text': obj.text,
                                      'correct_answer': obj.correct_answer, 'ORDER': str(order), **kw}
        response = self.client.post(f'/rounds/{round_.id}/edit/', round_data(
            title='Синхрон', existing=3,
            questions=[q(first, 2), q(second, 1, text='3+3=?'), q(third, 3, DELETE='on'), {'text': ''}],
        ) | {'q-TOTAL_FORMS': '4'})
        self.assertRedirects(response, f'/quizzes/{quiz.id}/edit/')
        self.assertEqual(
            list(round_.questions.values_list('text', 'order')),
            [('3+3=?', 1), ('2+2?', 2)],
        )
        self.assertFalse(Question.objects.filter(pk=third.pk).exists())

    def test_round_pages_render(self):
        quiz, round_ = self.make_quiz()
        new_page = self.client.get(f'/quizzes/{quiz.id}/rounds/new/?type=sync')
        self.assertContains(new_page, 'Новый раунд')
        self.assertContains(new_page, 'name="q-TOTAL_FORMS" value="3"')
        self.assertContains(new_page, 'enctype="multipart/form-data"')
        edit_page = self.client.get(f'/rounds/{round_.id}/edit/')
        self.assertContains(edit_page, '2+2?')
        self.assertContains(edit_page, 'Удалить вопрос')
        self.assertContains(edit_page, 'name="q-TOTAL_FORMS" value="2"')

    def test_save_and_add_more_returns_to_round(self):
        quiz, round_ = self.make_quiz()
        question = round_.questions.get()
        response = self.client.post(f'/rounds/{round_.id}/edit/', round_data(
            title='Синхрон', existing=1, add_more='1',
            questions=[{'id': str(question.id), 'round': str(round_.id), 'text': '2+2?',
                        'correct_answer': '4', 'ORDER': '1'}],
        ))
        self.assertRedirects(response, f'/rounds/{round_.id}/edit/')

    def test_image_upload(self):
        quiz = Quiz.objects.create(title='Q', author=self.host)
        data = round_data(round_type='media', questions=[{'text': 'Что на картинке?', 'correct_answer': 'жёлтый'}])
        data['q-0-image'] = png_file()
        self.client.post(f'/quizzes/{quiz.id}/rounds/new/', data)
        question = Question.objects.get(round__quiz=quiz)
        self.assertTrue(question.image.name.startswith('questions/'))

    def test_non_image_upload_is_rejected(self):
        quiz = Quiz.objects.create(title='Q', author=self.host)
        data = round_data(questions=[{'text': 'Что?', 'correct_answer': 'x'}])
        data['q-0-image'] = SimpleUploadedFile('evil.png', b'not an image', content_type='image/png')
        response = self.client.post(f'/quizzes/{quiz.id}/rounds/new/', data)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Question.objects.exists())

    def test_move_and_delete_rounds_keep_numbering(self):
        quiz, first = self.make_quiz()
        second = Round.objects.create(quiz=quiz, title='Второй', round_type='buzzer', order=2)
        third = Round.objects.create(quiz=quiz, title='Третий', round_type='buzzer', order=3)
        self.client.post(f'/rounds/{third.id}/move/', {'direction': 'up'})
        self.assertEqual(list(quiz.rounds.values_list('title', flat=True)), ['Синхрон', 'Третий', 'Второй'])
        self.client.post(f'/rounds/{first.id}/delete/')
        self.assertEqual(list(quiz.rounds.values_list('title', 'order')), [('Третий', 1), ('Второй', 2)])
        self.assertFalse(Question.objects.filter(round_id=first.id).exists())

    def test_no_changes_while_game_is_running(self):
        quiz, round_ = self.make_quiz()
        session = services.create_session(quiz, self.host)
        services.start_game(session.id)
        self.assertContains(self.client.get(f'/quizzes/{quiz.id}/edit/'), 'идёт игра')
        self.client.post(f'/rounds/{round_.id}/delete/')
        self.client.post(f'/quizzes/{quiz.id}/delete/')
        self.client.post(f'/rounds/{round_.id}/edit/', round_data(title='Взлом', existing=1, questions=[
            {'id': str(round_.questions.get().id), 'round': str(round_.id), 'text': 'x', 'correct_answer': 'y'}]))
        round_.refresh_from_db()
        self.assertEqual(round_.title, 'Синхрон')
        self.assertTrue(Quiz.objects.filter(pk=quiz.pk).exists())
        services.finish_game(session.id)
        self.client.post(f'/rounds/{round_.id}/delete/')
        self.assertFalse(Round.objects.filter(pk=round_.pk).exists())

    def test_new_quiz_can_be_launched_end_to_end(self):
        self.client.post('/quizzes/new/', {'title': 'С нуля'})
        quiz = Quiz.objects.get(title='С нуля')
        self.client.post(f'/quizzes/{quiz.id}/rounds/new/', round_data(
            round_type='emoji', questions=[{'text': '🎄🎅', 'correct_answer': 'Новый год'}]))
        response = self.client.post('/api/sessions/', {'quiz_id': quiz.id})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response['Location'].startswith('/host/'))

    # --- выбор типа раунда и редакторы под тип ---

    def test_new_round_starts_with_type_cards(self):
        quiz, _ = self.make_quiz()
        page = self.client.get(f'/quizzes/{quiz.id}/rounds/new/')
        self.assertTemplateUsed(page, 'quizzes/round_type_choose.html')
        for key in ('buzzer', 'board', 'truefalse', 'sync', 'emoji', 'media'):
            self.assertContains(page, f'href="?type={key}"')
        self.assertContains(page, 'Раунд 2')
        # Неизвестный тип — снова карточки, а не форма.
        self.assertTemplateUsed(self.client.get(f'/quizzes/{quiz.id}/rounds/new/?type=nope'),
                                'quizzes/round_type_choose.html')

    def test_chosen_type_gets_its_defaults(self):
        quiz, _ = self.make_quiz()
        page = self.client.get(f'/quizzes/{quiz.id}/rounds/new/?type=board')
        self.assertTemplateUsed(page, 'quizzes/round_form.html')
        self.assertContains(page, 'data-type="board"')
        self.assertContains(page, 'value="Своя игра"')
        self.assertContains(page, 'id="board-editor"')
        self.assertTrue(page.context['round_form']['wrong_penalty'].value())
        tf = self.client.get(f'/quizzes/{quiz.id}/rounds/new/?type=truefalse')
        self.assertEqual(tf.context['round_form']['time_limit'].value(), 15)
        self.assertContains(tf, 'id="q-template"')

    def test_board_round_saved_from_table_cells(self):
        """Табло присылает обычные поля formset: тема, цена и порядок клеток."""
        quiz, _ = self.make_quiz()
        cells = [
            {'category': 'Мемы', 'points': '100', 'text': 'Мем 1', 'ORDER': '1'},
            {'category': 'Мемы', 'points': '200', 'text': 'Мем 2', 'correct_answer': 'кот', 'ORDER': '2'},
            {'category': 'Кино', 'points': '100', 'text': 'Фильм', 'ORDER': '3'},
            {},  # пустая клетка-заготовка — пропускается
        ]
        response = self.client.post(f'/quizzes/{quiz.id}/rounds/new/?type=board',
                                    round_data(title='Своя игра', round_type='board', questions=cells))
        self.assertRedirects(response, f'/quizzes/{quiz.id}/edit/')
        round_ = quiz.rounds.get(round_type='board')
        self.assertEqual(
            list(round_.questions.values_list('category', 'points', 'text', 'order')),
            [('Мемы', 100, 'Мем 1', 1), ('Мемы', 200, 'Мем 2', 2), ('Кино', 100, 'Фильм', 3)],
        )

    def test_truefalse_explanation_is_saved_and_optional(self):
        quiz = Quiz.objects.create(title='Q', author=self.host)
        page = self.client.get(f'/quizzes/{quiz.id}/rounds/new/?type=truefalse')
        self.assertContains(page, 'name="q-0-explanation"')
        before = quiz.content_fingerprint()
        response = self.client.post(f'/quizzes/{quiz.id}/rounds/new/', round_data(round_type='truefalse', questions=[
            {'text': 'Бананы радиоактивны', 'correct_answer': 'Правда', 'explanation': 'В них есть калий-40'},
            {'text': 'Молния не бьёт дважды', 'correct_answer': 'Миф'},
            {'text': '', 'explanation': ''},
        ]))
        self.assertRedirects(response, f'/quizzes/{quiz.id}/edit/')
        round_ = quiz.rounds.get()
        self.assertEqual(list(round_.questions.values_list('explanation', flat=True)), ['В них есть калий-40', ''])
        self.assertContains(self.client.get(f'/rounds/{round_.id}/edit/'), 'В них есть калий-40')

        # Модератор одобряет и пояснение тоже: его правка меняет отпечаток версии.
        saved = quiz.content_fingerprint()
        self.assertNotEqual(before, saved)
        round_.questions.filter(order=1).update(explanation='Другое')
        self.assertNotEqual(quiz.content_fingerprint(), saved)

    def test_too_long_explanation_is_rejected(self):
        quiz = Quiz.objects.create(title='Q', author=self.host)
        response = self.client.post(f'/quizzes/{quiz.id}/rounds/new/', round_data(round_type='truefalse', questions=[
            {'text': 'Утверждение', 'correct_answer': 'Миф', 'explanation': 'я' * 501}]))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(quiz.rounds.exists())

    def test_round_type_icon_on_quiz_page(self):
        quiz, _ = self.make_quiz()
        self.assertContains(self.client.get(f'/quizzes/{quiz.id}/edit/'), '✍️ Синхрон')

    # --- новогоднее оформление ---

    def test_christmas_checkbox_on_create(self):
        page = self.client.get('/quizzes/new/')
        self.assertContains(page, 'name="christmas"')
        self.assertContains(page, 'xmas.js')            # предпросмотр темы прямо на странице
        self.assertNotContains(page, 'theme-xmas')
        self.client.post('/quizzes/new/', {'title': 'Ёлка', 'christmas': 'on'})
        quiz = Quiz.objects.get(title='Ёлка')
        self.assertTrue(quiz.christmas)
        self.assertContains(self.client.get(f'/quizzes/{quiz.id}/edit/'), 'theme-xmas')
        self.assertContains(self.client.get(f'/quizzes/{quiz.id}/rounds/new/'), 'theme-xmas')

    def test_christmas_toggle_does_not_send_to_moderation(self):
        quiz, _ = self.make_quiz(is_public=True)
        self.client.post(f'/quizzes/{quiz.id}/edit/', {'title': quiz.title, 'is_public': 'on', 'christmas': 'on'})
        quiz.refresh_from_db()
        self.assertTrue(quiz.christmas)
        self.assertEqual(quiz.moderation, Quiz.Moderation.APPROVED)

    def test_copy_keeps_christmas(self):
        quiz, _ = self.make_quiz(christmas=True)
        self.client.post(f'/quizzes/{quiz.id}/copy/')
        self.assertTrue(Quiz.objects.exclude(pk=quiz.pk).get().christmas)

    def test_game_screens_get_christmas_theme(self):
        quiz, _ = self.make_quiz(christmas=True)
        response = self.client.post('/api/sessions/', {'quiz_id': quiz.id})
        host = self.client.get(response['Location'])
        self.assertContains(host, 'theme-xmas')
        self.assertContains(host, 'xmas.css')
        code = host.context['session'].join_code
        for url in (f'/screen/{code}/', f'/join/{code}/'):
            page = self.client.get(url)
            self.assertContains(page, 'theme-xmas', msg_prefix=url)
            self.assertContains(page, 'Новым годом', msg_prefix=url)

    def test_plain_quiz_has_no_christmas_theme(self):
        quiz, _ = self.make_quiz()
        response = self.client.post('/api/sessions/', {'quiz_id': quiz.id})
        host = self.client.get(response['Location'])
        self.assertNotContains(host, 'theme-xmas')
        self.assertNotContains(host, 'xmas.js')
