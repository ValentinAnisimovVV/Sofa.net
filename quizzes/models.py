import hashlib
import json
import unicodedata

from django.contrib.auth.models import User
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.urls import reverse


def normalize_answer(value):
    """Приводит ответ к виду для сравнения: регистр, «ё»/«е», знаки препинания и лишние пробелы."""
    value = (value or '').lower().replace('ё', 'е')
    # Убираем только знаки препинания (категория P*). Эмодзи (So) сохраняем.
    value = ''.join(ch for ch in value if not unicodedata.category(ch).startswith('P'))
    return ' '.join(value.split())


TRUTH, MYTH = 'truth', 'myth'
TRUTH_WORDS = {'правда', 'да', 'верно', 'истина', 'true'}
MYTH_WORDS = {'миф', 'ложь', 'нет', 'неверно', 'неправда', 'false'}
TRUTH_LABELS = {TRUTH: 'Правда', MYTH: 'Миф'}


def truth_value(value):
    """«Правда», «да», «truth» → 'truth'; «Миф», «ложь», «myth» → 'myth'; остальное → None."""
    text = normalize_answer(value)
    if text in TRUTH_WORDS or text == TRUTH:
        return TRUTH
    if text in MYTH_WORDS or text == MYTH:
        return MYTH
    return None


# Типы раундов, где отвечают кнопкой «кто первый», а решение принимает ведущий.
BUZZER_ROUND_TYPES = {'buzzer', 'board'}


# Столько жалоб от разных ведущих скрывают публичный квиз до проверки модератором.
REPORTS_TO_HIDE = 3


class QuizQuerySet(models.QuerySet):
    def visible_to(self, user):
        """Квизы, которые ведущий может запустить: свои и одобренные публичные."""
        return self.filter(
            models.Q(author=user) | models.Q(is_public=True, moderation=Quiz.Moderation.APPROVED)
        )

    def awaiting_review(self):
        """Очередь модератора: публичные квизы, которые ещё никто не проверил после последней правки."""
        return self.filter(is_public=True, moderation=Quiz.Moderation.PENDING)


class Quiz(models.Model):
    """Квиз целиком — набор раундов."""

    class Moderation(models.TextChoices):
        PENDING = 'pending', 'На проверке'
        APPROVED = 'approved', 'Одобрен'
        REJECTED = 'rejected', 'Отклонён'

    title = models.CharField(max_length=200, verbose_name='Название')
    author = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='quizzes',
        verbose_name='Автор',
    )
    description = models.TextField(blank=True, verbose_name='Описание')
    is_public = models.BooleanField(default=False, verbose_name='Публичный')
    # Оформление, а не содержимое: на модерацию не влияет.
    christmas = models.BooleanField(default=False, verbose_name='Новогоднее оформление')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создан')

    # Модерация. «Одобрен» относится к содержимому на момент проверки:
    # любая правка квиза, раундов или вопросов возвращает его на проверку.
    moderation = models.CharField(
        max_length=10,
        choices=Moderation.choices,
        default=Moderation.PENDING,
        verbose_name='Модерация',
    )
    moderation_note = models.TextField(blank=True, verbose_name='Комментарий модератора')
    moderated_at = models.DateTimeField(null=True, blank=True, verbose_name='Проверен')
    moderated_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='+',
        verbose_name='Модератор',
    )

    objects = QuizQuerySet.as_manager()

    class Meta:
        verbose_name = 'Квиз'
        verbose_name_plural = 'Квизы'
        ordering = ['-created_at']
        permissions = [('moderate_quiz', 'Может проверять публичные квизы')]

    def __str__(self):
        return self.title

    @property
    def is_listed(self):
        """Виден ли квиз другим ведущим."""
        return self.is_public and self.moderation == self.Moderation.APPROVED

    def content_changed(self):
        """Содержимое изменилось — снова нужна проверка. Возвращает True, если квиз ушёл в очередь."""
        if self.moderation == self.Moderation.PENDING:
            return False
        self.moderation = self.Moderation.PENDING
        Quiz.objects.filter(pk=self.pk).update(moderation=self.Moderation.PENDING)
        return self.is_public

    def content_fingerprint(self):
        """Отпечаток всего, что видят игроки. Модератор одобряет именно ту версию, которую смотрел."""
        parts = [self.title, self.description]
        for round_ in self.rounds.prefetch_related('questions').order_by('order', 'id'):
            parts += [str(round_.pk), round_.title, round_.round_type]
            for q in round_.questions.all():
                parts += [str(q.pk), q.category, q.text, q.image.name if q.image else '', q.correct_answer,
                          json.dumps(q.acceptable_answers, ensure_ascii=False), q.explanation]
        return hashlib.sha256('\x1f'.join(parts).encode('utf-8')).hexdigest()[:32]

    def get_edit_url(self):
        return reverse('quiz_edit', args=[self.pk])

    def validation_problems(self):
        """Что мешает провести этот квиз. Пустой список — квиз готов к игре."""
        problems = []
        rounds = list(self.rounds.prefetch_related('questions'))
        if not rounds:
            return ['В квизе нет раундов']
        for round_ in rounds:
            questions = list(round_.questions.all())
            if not questions:
                problems.append(f'Раунд «{round_.title}» пуст — добавьте вопросы')
            for question in questions:
                label = f'«{round_.title}», вопрос {question.order}'
                if round_.round_type == 'truefalse':
                    if truth_value(question.correct_answer) is None:
                        problems.append(f'{label}: правильный ответ должен быть «Правда» или «Миф»')
                elif round_.round_type not in BUZZER_ROUND_TYPES and not question.has_answer:
                    problems.append(f'{label}: не указан правильный ответ — все ответы будут неверными')
                if question.effective_time_limit < 1:
                    problems.append(f'{label}: время на вопрос должно быть не меньше 1 секунды')
        return problems


class Round(models.Model):
    """Раунд внутри квиза — например, «Своя игра» или «Эмодзи-ребусы»."""
    ROUND_TYPES = [
        ('buzzer', 'Кнопка (кто первый)'),
        ('board', 'Своя игра (табло с ценами)'),
        ('truefalse', 'Правда или миф (флажки)'),
        ('sync', 'Синхрон (текстовый ответ)'),
        ('emoji', 'Эмодзи-ребус'),
        ('media', 'Где логика? (картинка)'),
    ]

    quiz = models.ForeignKey(
        Quiz,
        related_name='rounds',
        on_delete=models.CASCADE,
        verbose_name='Квиз',
    )
    order = models.PositiveIntegerField(default=0, verbose_name='Порядок')
    round_type = models.CharField(
        max_length=20,
        choices=ROUND_TYPES,
        default='buzzer',
        verbose_name='Тип раунда',
    )
    title = models.CharField(max_length=200, verbose_name='Название раунда')
    time_limit = models.PositiveIntegerField(
        default=30,
        validators=[MinValueValidator(1)],
        verbose_name='Время на вопрос (сек)',
    )
    points = models.PositiveIntegerField(default=100, verbose_name='Очки за правильный ответ')
    wrong_penalty = models.BooleanField(
        default=False,
        verbose_name='Штраф за неверный ответ — вычитать цену вопроса',
        help_text='Для раундов с кнопкой («Кнопка», «Своя игра»). В классической «Своей игре» штраф есть.',
    )

    class Meta:
        verbose_name = 'Раунд'
        verbose_name_plural = 'Раунды'
        ordering = ['order']

    def __str__(self):
        return f'{self.quiz.title} — {self.title}'

    @property
    def type_icon(self):
        from .round_types import ROUND_TYPE_INFO
        return ROUND_TYPE_INFO.get(self.round_type, {}).get('icon', '')


class Question(models.Model):
    """Один вопрос внутри раунда."""
    round = models.ForeignKey(
        Round,
        related_name='questions',
        on_delete=models.CASCADE,
        verbose_name='Раунд',
    )
    order = models.PositiveIntegerField(default=0, verbose_name='Порядок')
    category = models.CharField(
        max_length=100,
        blank=True,
        verbose_name='Категория',
        help_text='Для «Своей игры»: строка табло, например «Мемы»',
    )
    text = models.TextField(verbose_name='Текст вопроса')
    image = models.ImageField(
        upload_to='questions/',
        blank=True,
        null=True,
        verbose_name='Картинка',
    )
    correct_answer = models.CharField(
        max_length=300,
        blank=True,
        verbose_name='Правильный ответ',
    )
    acceptable_answers = models.JSONField(
        default=list,
        blank=True,
        verbose_name='Допустимые варианты ответа',
        help_text='Список строк: ["ёлка", "елка", "новогодняя ёлка"]',
    )
    explanation = models.TextField(
        max_length=500,
        blank=True,
        verbose_name='Пояснение',
        help_text='Для «Правда или миф»: почему это правда или миф. Игроки увидят его после ответа.',
    )
    points = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name='Очки за вопрос',
        help_text='Пусто — берётся из раунда',
    )
    time_limit = models.PositiveIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
        verbose_name='Время на вопрос (сек)',
        help_text='Пусто — берётся из раунда',
    )

    class Meta:
        verbose_name = 'Вопрос'
        verbose_name_plural = 'Вопросы'
        ordering = ['order']

    def __str__(self):
        return f'{self.round.title} #{self.order}: {self.text[:50]}'

    def _round_or_none(self):
        try:
            return self.round
        except ObjectDoesNotExist:
            return None

    @property
    def has_answer(self):
        """Есть ли хотя бы один вариант правильного ответа."""
        if normalize_answer(self.correct_answer):
            return True
        if isinstance(self.acceptable_answers, list):
            return any(normalize_answer(a) for a in self.acceptable_answers if isinstance(a, str))
        return False

    def clean(self):
        super().clean()
        if not isinstance(self.acceptable_answers, list) or not all(
            isinstance(a, str) for a in self.acceptable_answers
        ):
            raise ValidationError({'acceptable_answers': 'Нужен список строк, например ["ёлка", "елка"]'})
        round_ = self._round_or_none()
        if round_ is None:
            return
        if round_.round_type == 'truefalse':
            if truth_value(self.correct_answer) is None:
                raise ValidationError({'correct_answer': 'В раунде «Правда или миф» ответ — «Правда» или «Миф»'})
        elif round_.round_type not in BUZZER_ROUND_TYPES and not self.has_answer:
            raise ValidationError({
                'correct_answer': 'В текстовом раунде укажите правильный ответ или допустимые варианты',
            })

    @property
    def effective_points(self):
        return self.points if self.points is not None else self.round.points

    @property
    def effective_time_limit(self):
        return self.time_limit if self.time_limit is not None else self.round.time_limit

    @property
    def is_buzzer(self):
        return self.round.round_type in BUZZER_ROUND_TYPES

    @property
    def is_true_false(self):
        return self.round.round_type == 'truefalse'

    def accepts(self, answer):
        """Засчитывается ли текстовый ответ игрока."""
        if self.is_true_false:
            given = truth_value(answer)
            return given is not None and given == truth_value(self.correct_answer)
        given = normalize_answer(answer)
        if not given:
            return False
        variants = {normalize_answer(self.correct_answer)}
        if isinstance(self.acceptable_answers, list):
            variants.update(normalize_answer(a) for a in self.acceptable_answers if isinstance(a, str))
        variants.discard('')
        return given in variants


class QuizReport(models.Model):
    """Жалоба ведущего на чужой публичный квиз."""

    class Reason(models.TextChoices):
        OFFENSIVE = 'offensive', 'Оскорбления, травля, разжигание ненависти'
        ADULT = 'adult', 'Контент 18+ или жестокость'
        ILLEGAL = 'illegal', 'Незаконный контент'
        SPAM = 'spam', 'Спам или реклама'
        COPYRIGHT = 'copyright', 'Нарушение авторских прав'
        OTHER = 'other', 'Другое'

    quiz = models.ForeignKey(Quiz, on_delete=models.CASCADE, related_name='reports', verbose_name='Квиз')
    reporter = models.ForeignKey(User, on_delete=models.CASCADE, related_name='quiz_reports', verbose_name='Кто пожаловался')
    reason = models.CharField(max_length=20, choices=Reason.choices, verbose_name='Причина')
    comment = models.TextField(max_length=500, blank=True, verbose_name='Комментарий')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создана')
    resolved = models.BooleanField(default=False, verbose_name='Рассмотрена')

    class Meta:
        verbose_name = 'Жалоба'
        verbose_name_plural = 'Жалобы'
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=['quiz', 'reporter'], name='uniq_report_per_user'),
        ]

    def __str__(self):
        return f'{self.quiz.title}: {self.get_reason_display()}'