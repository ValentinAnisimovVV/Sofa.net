import io
import shutil
import tempfile
import zipfile
from xml.sax.saxutils import escape

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from quizzes.models import Question, Quiz
from quizzes.pptx_import import answer_variants, parse_presentation

MEDIA = tempfile.mkdtemp(prefix='sofa-test-media-')

A = 'http://schemas.openxmlformats.org/drawingml/2006/main'
P = 'http://schemas.openxmlformats.org/presentationml/2006/main'
R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
PKG = 'http://schemas.openxmlformats.org/package/2006/relationships'


def _png():
    out = io.BytesIO()
    Image.new('RGB', (4, 4), 'red').save(out, 'PNG')
    return out.getvalue()


PNG = _png()


def _para(text, link=None):
    click = f'<a:hlinkClick r:id="{link}"/>' if link else ''
    return f'<a:p><a:r><a:rPr>{click}</a:rPr><a:t>{escape(text)}</a:t></a:r></a:p>'


def build_pptx(slides):
    """slides: список словарей {'text': [...], 'image': bool, 'board': [[(текст, номер слайда|None)]]}."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        ids = ''.join(f'<p:sldId id="{256 + i}" r:id="rId{i + 1}"/>' for i in range(len(slides)))
        z.writestr('ppt/presentation.xml', f'<p:presentation xmlns:p="{P}" xmlns:r="{R}">'
                                           f'<p:sldIdLst>{ids}</p:sldIdLst></p:presentation>')
        rels = ''.join(f'<Relationship Id="rId{i + 1}" Target="slides/slide{i + 1}.xml"/>' for i in range(len(slides)))
        z.writestr('ppt/_rels/presentation.xml.rels', f'<Relationships xmlns="{PKG}">{rels}</Relationships>')
        z.writestr('ppt/media/image1.png', PNG)
        for i, s in enumerate(slides, start=1):
            body, slide_rels = ''.join(_para(t) for t in s.get('text', [])), []
            if s.get('image'):
                body += f'<a:blip r:embed="rIdImg"/>'
                slide_rels.append('<Relationship Id="rIdImg" Target="../media/image1.png"/>')
            if s.get('board'):
                rows = ''
                for row in s['board']:
                    cells = ''
                    for text, target in row:
                        link = None
                        if target:
                            link = f'rIdL{target}'
                            slide_rels.append(f'<Relationship Id="{link}" Target="slide{target}.xml"/>')
                        cells += f'<a:tc><a:txBody>{_para(text, link)}</a:txBody></a:tc>'
                    rows += f'<a:tr>{cells}</a:tr>'
                body += f'<a:tbl>{rows}</a:tbl>'
            z.writestr(f'ppt/slides/slide{i}.xml', f'<p:sld xmlns:p="{P}" xmlns:a="{A}" xmlns:r="{R}">{body}</p:sld>')
            z.writestr(f'ppt/slides/_rels/slide{i}.xml.rels',
                       f'<Relationships xmlns="{PKG}">{"".join(dict.fromkeys(slide_rels))}</Relationships>')
    buf.seek(0)
    return buf


SAMPLE = [
    {'text': ['QUIZ']},                                             # 1 титул — пропуск
    {'text': ['раунд 1', 'ПРАВДА ИЛИ МИФ']},                         # 2
    {'text': ['Вопрос 1']},                                         # 3 заставка
    {'text': ['Вопрос:', 'бананы радиоактивны']},                   # 4
    {'text': ['Ответ: Правда', 'Калий-40.']},                       # 5
    {'text': ['раунд 2']},                                          # 6
    {'text': ['Цель: правила']},                                    # 7
    {'board': [[('Кино', None), ('200', 11), ('400', 9)],           # 8 поле: строка = категория
               [('Мемы', None), ('400', 13)]]},
    {'text': ['Вопрос про кино за 400?']},                          # 9
    {'text': ['Ответ: Пеле / Марадона']},
    {'text': ['Кино за 200?']},                                     # 11
    {'text': ['Ответ: да']},
    {'text': [], 'image': True},                                    # 13 картинка-загадка
    {'text': ['Ответ: шуба']},
    {'text': ['Подсчет баллов']},                                   # без ответа — предупреждение
]


@override_settings(MEDIA_ROOT=MEDIA)
class PptxImportTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def test_parse_rounds_board_and_answers(self):
        rounds, warnings = parse_presentation(build_pptx(SAMPLE))
        self.assertEqual([r.title for r in rounds], ['Правда или миф', 'Своя игра'])
        self.assertTrue(rounds[0].is_true_false)
        self.assertEqual(rounds[0].questions[0].text, 'Бананы радиоактивны')
        self.assertEqual(rounds[0].questions[0].answer, 'Правда')
        board = rounds[1].questions
        self.assertEqual([q.points for q in board], [200, 400, 400])   # порядок поля, а не слайдов
        self.assertEqual(board[0].text, 'Кино за 200?')
        self.assertEqual([q.category for q in board], ['Кино', 'Кино', 'Мемы'])
        self.assertEqual(board[2].text, 'Что загадано на картинке?')
        self.assertEqual(rounds[1].round_type, 'board')
        self.assertEqual(rounds[0].round_type, 'truefalse')
        self.assertEqual(board[1].answer, 'Пеле / Марадона')
        self.assertEqual(len(warnings), 1)

    def test_answer_variants(self):
        self.assertEqual(answer_variants('Пеле / Марадона'), ['Пеле', 'Марадона'])
        self.assertEqual(answer_variants('длина × ширина'), [])

    def test_command_creates_quiz(self):
        User.objects.create_user('host', password='x')
        path = tempfile.NamedTemporaryFile(suffix='.pptx', delete=False, dir=MEDIA).name
        with open(path, 'wb') as f:
            f.write(build_pptx(SAMPLE).getvalue())
        call_command('import_pptx', path, owner='host', title='Импорт', stdout=io.StringIO())
        quiz = Quiz.objects.get(title='Импорт')
        r1, r2 = quiz.rounds.order_by('order')
        self.assertEqual(r1.round_type, 'truefalse')
        self.assertEqual(r2.round_type, 'board')
        self.assertTrue(r2.wrong_penalty)
        self.assertFalse(r1.wrong_penalty)
        self.assertEqual(r2.questions.get(correct_answer='шуба').category, 'Мемы')
        image_q = r2.questions.get(correct_answer='шуба')
        self.assertTrue(image_q.image)
        self.assertEqual(image_q.points, 400)
        self.assertEqual(quiz.validation_problems(), [])
        self.assertFalse(quiz.christmas)
        call_command('import_pptx', path, owner='host', title='Ёлка', christmas=True, stdout=io.StringIO())
        self.assertTrue(Quiz.objects.get(title='Ёлка').christmas)


@override_settings(MEDIA_ROOT=MEDIA)
class PptxUploadViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('host', password='x')
        self.client.force_login(self.user)
        self.url = reverse('quiz_import')

    def upload(self, content, name='мой_квиз.pptx', **extra):
        return self.client.post(self.url, {'file': SimpleUploadedFile(name, content), **extra})

    def test_upload_creates_private_quiz(self):
        response = self.upload(build_pptx(SAMPLE).getvalue())
        quiz = Quiz.objects.get(author=self.user)
        self.assertRedirects(response, quiz.get_edit_url())
        self.assertEqual(quiz.title, 'мой квиз')
        self.assertFalse(quiz.is_public)
        self.assertEqual(quiz.rounds.count(), 2)
        self.assertTrue(quiz.rounds.get(order=2).questions.get(correct_answer='шуба').image)

    def test_title_from_form(self):
        self.upload(build_pptx(SAMPLE).getvalue(), title='Новогодний')
        self.assertTrue(Quiz.objects.filter(author=self.user, title='Новогодний').exists())

    def test_christmas_checkbox(self):
        page = self.client.get(self.url)
        self.assertContains(page, 'name="christmas"')
        self.assertContains(page, 'xmas.js')            # предпросмотр темы прямо на странице
        self.assertNotContains(page, 'theme-xmas')

        # После ошибки в файле галочка и тема остаются включёнными.
        failed = self.upload(b'not a zip at all', christmas='on')
        self.assertContains(failed, 'theme-xmas')
        self.assertTrue(failed.context['form']['christmas'].value())

        response = self.upload(build_pptx(SAMPLE).getvalue(), title='Ёлка', christmas='on')
        self.assertTrue(Quiz.objects.get(title='Ёлка').christmas)
        self.assertContains(self.client.get(response.url), 'theme-xmas')
        self.upload(build_pptx(SAMPLE).getvalue(), title='Обычный')
        self.assertFalse(Quiz.objects.get(title='Обычный').christmas)

    def test_wrong_extension_and_broken_file_are_rejected(self):
        response = self.upload(b'hello', name='quiz.ppt')
        self.assertContains(response, 'Нужен файл .pptx')
        response = self.upload(b'not a zip at all')
        self.assertContains(response, 'Это не файл PowerPoint')
        self.assertFalse(Quiz.objects.exists())

    def test_presentation_without_rounds(self):
        response = self.upload(build_pptx([{'text': ['Просто слайд']}]).getvalue())
        self.assertContains(response, 'Не нашлось ни одного раунда')

    def test_xml_entities_are_refused(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as z:
            z.writestr('ppt/presentation.xml', '<!DOCTYPE x [<!ENTITY a "aaaa">]><x>&a;</x>')
        response = self.upload(buf.getvalue())
        self.assertContains(response, 'недопустимые конструкции')

    def test_fake_image_is_skipped(self):
        slides = [{'text': ['раунд 1']}, {'text': [], 'image': True}, {'text': ['Ответ: кот']}]
        data = build_pptx(slides).getvalue()
        # Подменяем картинку мусором — вопрос сохранится без неё, с предупреждением.
        src, buf = zipfile.ZipFile(io.BytesIO(data)), io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as z:
            for item in src.infolist():
                z.writestr(item, b'<script>' if item.filename.endswith('.png') else src.read(item))
        response = self.upload(buf.getvalue())
        question = Question.objects.get(round__quiz__author=self.user)
        self.assertFalse(question.image)
        self.assertContains(self.client.get(response.url), 'не удалось загрузить')

    def test_login_required(self):
        self.client.logout()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 302)
        self.assertIn('/accounts/login/', response.url)
