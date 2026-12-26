"""Разбор презентации PowerPoint (.pptx) с квизом — без внешних зависимостей (zip + XML).

Ожидаемая структура (как в типичной презентации для квиза):

- слайд «Раунд N» (+ необязательное название) начинает раунд;
- слайды «Цель: …» (правила), «Вопрос N» / «Загадка N» (заставки) пропускаются;
- слайд с вопросом (текст и/или картинка, подпись «Вопрос:» отбрасывается),
  следом — слайд «Ответ: …»; пояснения на слайде ответа не переносятся;
- поле «Своей игры»: таблица, где ячейки-цены ссылаются на слайды вопросов.
  Раунд становится «Своей игрой» (табло): у вопросов категория и очки = цене.
- раунд, где все ответы «Правда»/«Миф», становится раундом «Правда или миф» (флажки).
"""
import io
import posixpath
import re
import zipfile
from dataclasses import dataclass, field
from xml.etree import ElementTree as ET

NS = {
    'a': 'http://schemas.openxmlformats.org/drawingml/2006/main',
    'p': 'http://schemas.openxmlformats.org/presentationml/2006/main',
    'r': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships',
    'rel': 'http://schemas.openxmlformats.org/package/2006/relationships',
}
R_ID = f'{{{NS["r"]}}}id'
R_EMBED = f'{{{NS["r"]}}}embed'
IMAGE_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp'}
IMAGE_ONLY_TEXT = 'Что загадано на картинке?'
TRUE_FALSE = {'правда', 'миф', 'ложь', 'да', 'нет'}

# Файл может прийти от любого ведущего: ограничиваем распаковку (zip-бомбы) и объём XML.
MAX_ENTRIES = 5000
MAX_XML_BYTES = 10 * 1024 * 1024
MAX_MEDIA_BYTES = 50 * 1024 * 1024     # больше пропускаем — на сайт всё равно идёт до 5 МБ
MAX_SLIDES = 1000


class PptxImportError(Exception):
    """Файл не удаётся разобрать; текст ошибки можно показать ведущему."""


ROUND_RE = re.compile(r'^раунд\s*\d+\s*[.:]?\s*(.*)$', re.I)
MARKER_RE = re.compile(r'^(вопрос|загадка|задание)\s*№?\s*\d+$', re.I)
ANSWER_RE = re.compile(r'^ответ\s*:\s*(.*)$', re.I | re.S)
QUESTION_LABEL_RE = re.compile(r'^вопрос\s*:?\s*', re.I)


@dataclass
class Slide:
    path: str
    paragraphs: list
    images: list            # пути внутри архива (ppt/media/…)
    links: list             # пути слайдов, на которые ведут гиперссылки
    table: list = None      # [[(текст, ссылка-или-None), …], …] — первая таблица слайда


@dataclass
class ParsedQuestion:
    text: str
    answer: str
    image: str = None       # путь внутри архива
    points: int = None
    category: str = ''
    source: str = ''
    slide_no: int = 0


@dataclass
class ParsedRound:
    title: str
    number: int
    questions: list = field(default_factory=list)
    board: dict = None      # путь слайда → (категория, цена, номер ячейки)

    @property
    def is_true_false(self):
        answers = {q.answer.strip().lower().rstrip('.!') for q in self.questions}
        return bool(answers) and answers <= TRUE_FALSE

    @property
    def round_type(self):
        if self.board and any(q.category for q in self.questions):
            return 'board'
        if self.is_true_false:
            return 'truefalse'
        return 'buzzer'


def _open(path_or_file):
    try:
        z = zipfile.ZipFile(path_or_file)
    except (zipfile.BadZipFile, OSError):
        raise PptxImportError('Это не файл PowerPoint (.pptx). Старый формат .ppt сохраните заново как .pptx.')
    if len(z.infolist()) > MAX_ENTRIES:
        z.close()
        raise PptxImportError('В файле слишком много частей — это не похоже на обычную презентацию.')
    return z


def _read(z, name, limit):
    """Читает часть архива, не распаковывая больше limit байт (размер в заголовке zip можно подделать)."""
    try:
        with z.open(name) as f:
            data = f.read(limit + 1)
    except KeyError:
        raise PptxImportError(f'В файле нет части {name} — презентация повреждена.')
    except (zipfile.BadZipFile, NotImplementedError, OSError, EOFError):
        raise PptxImportError('Файл повреждён — не удаётся распаковать.')
    if len(data) > limit:
        return None
    return data


def _xml(z, name):
    data = _read(z, name, MAX_XML_BYTES)
    if data is None:
        raise PptxImportError(f'Часть {name} слишком большая.')
    if b'<!DOCTYPE' in data or b'<!ENTITY' in data:
        raise PptxImportError('Файл содержит недопустимые конструкции XML.')
    try:
        return ET.fromstring(data)
    except ET.ParseError:
        raise PptxImportError(f'Часть {name} повреждена.')


def _rels(z, part):
    folder, name = posixpath.split(part)
    rels_path = posixpath.join(folder, '_rels', name + '.rels')
    if rels_path not in z.namelist():
        return {}
    root = _xml(z, rels_path)
    result = {}
    for rel in root.findall('rel:Relationship', NS):
        if rel.get('TargetMode') == 'External':
            continue
        target = rel.get('Target') or ''
        if target.startswith('/'):
            result[rel.get('Id')] = target.lstrip('/')
        else:
            result[rel.get('Id')] = posixpath.normpath(posixpath.join(folder, target))
    return result


def _paragraph_text(p):
    parts = []
    for node in p.iter():
        if node.tag == f'{{{NS["a"]}}}t' and node.text:
            parts.append(node.text)
        elif node.tag == f'{{{NS["a"]}}}br':
            parts.append(' ')
    return ' '.join(''.join(parts).split())


def _slide_order(z):
    pres = 'ppt/presentation.xml'
    rels = _rels(z, pres)
    root = _xml(z, pres)
    order = [rels[s.get(R_ID)] for s in root.findall('p:sldIdLst/p:sldId', NS) if s.get(R_ID) in rels]
    if len(order) > MAX_SLIDES:
        raise PptxImportError(f'Слайдов больше {MAX_SLIDES}.')
    return order


def read_slides(path_or_file):
    """Слайды презентации в порядке показа."""
    with _open(path_or_file) as z:
        slides = []
        for part in _slide_order(z):
            rels = _rels(z, part)
            root = _xml(z, part)
            paragraphs = [t for t in (_paragraph_text(p) for p in root.iter(f'{{{NS["a"]}}}p')) if t]
            images = []
            for blip in root.iter(f'{{{NS["a"]}}}blip'):
                target = rels.get(blip.get(R_EMBED))
                if target and target.rsplit('.', 1)[-1].lower() in IMAGE_EXTENSIONS and target not in images:
                    images.append(target)
            links = [rels[h.get(R_ID)] for h in root.iter(f'{{{NS["a"]}}}hlinkClick')
                     if rels.get(h.get(R_ID), '').startswith('ppt/slides/slide')]
            table = None
            tbl = root.find('.//a:tbl', NS)
            if tbl is not None:
                table = []
                for tr in tbl.findall('a:tr', NS):
                    row = []
                    for tc in tr.findall('a:tc', NS):
                        text = ' '.join(t for t in (_paragraph_text(p) for p in tc.iter(f'{{{NS["a"]}}}p')) if t)
                        link = next((rels.get(h.get(R_ID)) for h in tc.iter(f'{{{NS["a"]}}}hlinkClick')
                                     if rels.get(h.get(R_ID), '').startswith('ppt/slides/slide')), None)
                        row.append((text, link))
                    table.append(row)
            slides.append(Slide(part, paragraphs, images, links, table))
        return slides


def read_media(path_or_file, names):
    """Картинки по именам; слишком большие или отсутствующие — None."""
    result = {}
    with _open(path_or_file) as z:
        for name in names:
            try:
                result[name] = _read(z, name, MAX_MEDIA_BYTES)
            except PptxImportError:
                result[name] = None
    return result


def _price(text):
    digits = re.sub(r'\D', '', text)
    return int(digits) if digits else None


def _parse_board(table):
    """Поле «Своей игры» → {слайд: (категория, цена, номер)}. Категории — строками или столбцами."""
    board = {}
    if not table:
        return board
    header_is_categories = all(link is None for _, link in table[0]) and len(table) > 1
    if header_is_categories:
        categories = [text for text, _ in table[0]]
        for col in range(len(categories)):
            for row in table[1:]:
                if col < len(row) and row[col][1]:
                    board.setdefault(row[col][1], (categories[col], _price(row[col][0]), len(board)))
    else:
        for row in table:
            category = ''
            for text, link in row:
                if link is None:
                    category = text or category
                else:
                    board.setdefault(link, (category, _price(text), len(board)))
    return board


def parse_presentation(path_or_file):
    """Раунды с вопросами и предупреждения о том, что не удалось разобрать."""
    slides = read_slides(path_or_file)
    rounds, warnings = [], []
    current, pending = None, None

    def drop_pending():
        nonlocal pending
        if pending is not None:
            warnings.append(f'Слайд {pending.slide_no}: вопрос без слайда «Ответ:» пропущен')
            pending = None

    for slide_no, slide in enumerate(slides, start=1):
        paras = slide.paragraphs
        first = paras[0] if paras else ''

        round_match = ROUND_RE.match(first)
        if round_match:
            drop_pending()
            rest = [round_match.group(1)] + paras[1:]
            title = ' '.join(t for t in rest if t).strip(' «»"')
            if title.isupper():
                title = title.capitalize()
            current = ParsedRound(title=title, number=len(rounds) + 1)
            rounds.append(current)
            continue
        if current is None:
            continue
        if slide.table and sum(1 for row in slide.table for _, link in row if link) >= 2:
            current.board = _parse_board(slide.table)
            if not current.title:
                current.title = 'Своя игра'
            continue
        if first.lower().startswith('цель:') or (len(paras) == 1 and MARKER_RE.match(first)):
            continue

        answer_idx = next((i for i, t in enumerate(paras) if ANSWER_RE.match(t)), None)
        if answer_idx is not None:
            answer = ANSWER_RE.match(paras[answer_idx]).group(1).strip()
            if not answer and answer_idx + 1 < len(paras):
                answer = paras[answer_idx + 1]
            if pending is None:
                warnings.append(f'Слайд {slide_no}: ответ «{answer[:60]}» без вопроса пропущен')
                continue
            pending.answer = answer
            current.questions.append(pending)
            pending = None
            continue

        text_parts = [QUESTION_LABEL_RE.sub('', t) if i == 0 else t for i, t in enumerate(paras)]
        text = ' '.join(t for t in text_parts if t and t.strip() not in {'+', '?'}).strip()
        if not text and not slide.images:
            continue
        drop_pending()
        text = text[0].upper() + text[1:] if text else IMAGE_ONLY_TEXT
        pending = ParsedQuestion(text=text, answer='', image=slide.images[0] if slide.images else None,
                                 source=slide.path, slide_no=slide_no)
    drop_pending()

    for round_ in rounds:
        if round_.board:
            ordered = sorted(round_.questions, key=lambda q: round_.board.get(q.source, ('', 0, 10 ** 6))[2])
            for q in ordered:
                if q.source in round_.board:
                    category, price, _ = round_.board[q.source]
                    q.category = (category or '')[:100]
                    q.points = min(price, 10000) if price is not None else None
            round_.questions = ordered
        if not round_.title:
            round_.title = f'Раунд {round_.number}'
    rounds = [r for r in rounds if r.questions]
    return rounds, warnings


def answer_variants(answer):
    """«Пеле / Марадона» → ['Пеле', 'Марадона']; одиночный ответ — пустой список."""
    parts = [p.strip()[:300] for p in re.split(r'\s+/\s+', answer) if p.strip()]
    return parts[:30] if len(parts) > 1 else []


# --- Создание квиза -------------------------------------------------------------

IMAGE_FORMATS = {'PNG': 'png', 'JPEG': 'jpg', 'GIF': 'gif', 'WEBP': 'webp'}
IMAGE_MAX_SIDE = 1920


def prepare_image(data, max_bytes):
    """Проверяет, что это настоящая картинка, и при необходимости ужимает. (байты, расширение) или None."""
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as img:
            fmt = img.format
            img.verify()
        if fmt in IMAGE_FORMATS and len(data) <= max_bytes:
            return data, IMAGE_FORMATS[fmt]
        with Image.open(io.BytesIO(data)) as img:
            img.load()
            img.thumbnail((IMAGE_MAX_SIDE, IMAGE_MAX_SIDE))
            out = io.BytesIO()
            if img.mode in ('RGBA', 'LA', 'P'):
                img.save(out, 'PNG', optimize=True)
                ext = 'png'
            else:
                img.convert('RGB').save(out, 'JPEG', quality=85, optimize=True)
                ext = 'jpg'
        if out.tell() > max_bytes:
            return None
        return out.getvalue(), ext
    except (Image.DecompressionBombError, OSError, SyntaxError, ValueError):
        return None


def check_limits(rounds):
    from .forms import MAX_QUESTIONS_PER_ROUND, MAX_ROUNDS_PER_QUIZ

    if not rounds:
        raise PptxImportError('Не нашлось ни одного раунда с вопросами. Нужны слайды «Раунд N», '
                              'затем слайд с вопросом и следом слайд «Ответ: …».')
    if len(rounds) > MAX_ROUNDS_PER_QUIZ:
        raise PptxImportError(f'Раундов {len(rounds)}, в квизе может быть не больше {MAX_ROUNDS_PER_QUIZ}.')
    for r in rounds:
        if len(r.questions) > MAX_QUESTIONS_PER_ROUND:
            raise PptxImportError(f'В раунде «{r.title}» {len(r.questions)} вопросов, '
                                  f'допускается не больше {MAX_QUESTIONS_PER_ROUND}.')


def import_quiz(path_or_file, author, title, rounds=None, warnings=None, christmas=False):
    """Создаёт приватный квиз из презентации. Возвращает (квиз, предупреждения).

    rounds/warnings можно передать готовыми (после parse_presentation), чтобы не разбирать файл дважды.
    """
    from django.core.files.base import ContentFile
    from django.db import transaction

    from .forms import IMAGE_MAX_BYTES
    from .models import Question, Quiz, Round

    if rounds is None:
        rounds, warnings = parse_presentation(path_or_file)
    warnings = list(warnings or [])
    check_limits(rounds)

    raw = read_media(path_or_file, {q.image for r in rounds for q in r.questions if q.image})
    images = {}
    for name, data in raw.items():
        prepared = prepare_image(data, IMAGE_MAX_BYTES) if data else None
        if prepared is None:
            warnings.append(f'Картинку {posixpath.basename(name)} не удалось загрузить — вопрос без неё')
        images[name] = prepared

    with transaction.atomic():
        quiz = Quiz.objects.create(title=title[:200], author=author, is_public=False, christmas=christmas)
        for r_order, r in enumerate(rounds, start=1):
            round_ = Round.objects.create(quiz=quiz, order=r_order, title=r.title[:200],
                                          round_type=r.round_type,
                                          wrong_penalty=r.round_type == 'board')
            for q_order, q in enumerate(r.questions, start=1):
                question = Question(round=round_, order=q_order, text=q.text, category=q.category,
                                    correct_answer=q.answer[:300], points=q.points,
                                    acceptable_answers=answer_variants(q.answer))
                prepared = images.get(q.image)
                if prepared:
                    data, ext = prepared
                    stem = posixpath.splitext(posixpath.basename(q.image))[0]
                    question.image.save(f'pptx_{stem}.{ext}', ContentFile(data), save=False)
                question.save()
    return quiz, warnings
