import secrets
import uuid

from django.contrib.auth.models import User
from django.db import models

from quizzes.models import Question, Quiz, Round

# Без похожих символов (0/O, 1/I/L), чтобы код легко диктовать.
JOIN_CODE_ALPHABET = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'


def generate_join_code(length=5):
    return ''.join(secrets.choice(JOIN_CODE_ALPHABET) for _ in range(length))


class GameSession(models.Model):
    """Одна игра: ведущий + игроки в одной комнате."""
    STATUS = [
        ('lobby', 'Лобби'),
        ('running', 'Идёт игра'),
        ('finished', 'Завершена'),
    ]
    # Фаза текущего вопроса:
    # idle — вопрос не открыт; open — принимаем кнопку/ответы;
    # locked — кнопка нажата, ждём решения ведущего; revealed — ответ показан;
    # board — табло «Своей игры», игрок выбирает вопрос.
    PHASE = [
        ('idle', 'Ожидание вопроса'),
        ('board', 'Выбор вопроса на табло'),
        ('open', 'Вопрос открыт'),
        ('locked', 'Ждём решения ведущего'),
        ('revealed', 'Ответ показан'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    join_code = models.CharField(max_length=8, unique=True, editable=False, default='', verbose_name='Код комнаты')
    quiz = models.ForeignKey(
        Quiz,
        on_delete=models.CASCADE,
        related_name='sessions',
        verbose_name='Квиз',
    )
    host = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='hosted_sessions',
        verbose_name='Ведущий',
    )
    status = models.CharField(max_length=20, choices=STATUS, default='lobby', verbose_name='Статус')
    phase = models.CharField(max_length=20, choices=PHASE, default='idle', verbose_name='Фаза вопроса')
    active_round = models.ForeignKey(
        Round,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='+',
        verbose_name='Текущий раунд',
    )
    active_question = models.ForeignKey(
        Question,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='+',
        verbose_name='Текущий вопрос',
    )
    question_number = models.PositiveIntegerField(default=0, verbose_name='Номер вопроса в игре')
    # id вопросов, которые уже открывались (или пропущены) в этой игре.
    played_questions = models.JSONField(default=list, blank=True, verbose_name='Сыгранные вопросы')
    # «Своя игра»: кто выбирает следующий вопрос на табло.
    chooser = models.ForeignKey(
        'Player',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='+',
        verbose_name='Выбирает вопрос',
    )
    deadline = models.DateTimeField(null=True, blank=True, verbose_name='Дедлайн ответа')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создана')
    started_at = models.DateTimeField(null=True, blank=True, verbose_name='Начата')
    finished_at = models.DateTimeField(null=True, blank=True, verbose_name='Завершена')

    class Meta:
        verbose_name = 'Игровая сессия'
        verbose_name_plural = 'Игровые сессии'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.quiz.title} ({self.get_status_display()}) [{self.join_code}]'

    def save(self, *args, **kwargs):
        if not self.join_code:
            for _ in range(20):
                code = generate_join_code()
                if not GameSession.objects.filter(join_code=code).exists():
                    self.join_code = code
                    break
        super().save(*args, **kwargs)


class Player(models.Model):
    """Игрок в сессии. Токен позволяет вернуться в игру после перезагрузки страницы."""
    session = models.ForeignKey(
        GameSession,
        related_name='players',
        on_delete=models.CASCADE,
        verbose_name='Сессия',
    )
    nickname = models.CharField(max_length=50, verbose_name='Ник')
    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, verbose_name='Токен')
    score = models.IntegerField(default=0, verbose_name='Очки')
    is_connected = models.BooleanField(default=False, verbose_name='В сети')
    # Канал текущего WebSocket-соединения. Нужен, чтобы закрытие СТАРОГО сокета
    # (например, после обрыва сети на телефоне) не помечало игрока «не в сети».
    channel_name = models.CharField(max_length=255, blank=True, default='', editable=False)
    joined_at = models.DateTimeField(auto_now_add=True, verbose_name='Вошёл')

    class Meta:
        verbose_name = 'Игрок'
        verbose_name_plural = 'Игроки'
        unique_together = ('session', 'nickname')

    def __str__(self):
        return f'{self.nickname} ({self.score} очков)'


class Buzz(models.Model):
    """Нажатие кнопки на вопросе кнопочного раунда."""
    session = models.ForeignKey(GameSession, on_delete=models.CASCADE, related_name='buzzes')
    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name='buzzes')
    player = models.ForeignKey(Player, on_delete=models.CASCADE, related_name='buzzes', verbose_name='Игрок')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Нажато')
    # None — ждёт решения ведущего; True/False — решение принято.
    is_correct = models.BooleanField(null=True, blank=True, verbose_name='Верно')
    points_awarded = models.IntegerField(default=0, verbose_name='Начислено очков')

    class Meta:
        verbose_name = 'Нажатие кнопки'
        verbose_name_plural = 'Нажатия кнопки'
        ordering = ['created_at', 'id']
        constraints = [
            models.UniqueConstraint(fields=['session', 'question', 'player'], name='uniq_buzz_per_player'),
        ]

    def __str__(self):
        return f'{self.player.nickname} → {self.question_id}'


class Answer(models.Model):
    """Текстовый ответ игрока (раунды sync / emoji / media)."""
    session = models.ForeignKey(GameSession, on_delete=models.CASCADE, related_name='answers')
    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name='answers')
    player = models.ForeignKey(Player, on_delete=models.CASCADE, related_name='answers', verbose_name='Игрок')
    text = models.CharField(max_length=300, verbose_name='Ответ')
    # «Правда или миф»: игрок уверен — очки ×2 за верный ответ, минус цена за неверный.
    confident = models.BooleanField(default=False, verbose_name='Уверен (×2)')
    submitted_at = models.DateTimeField(auto_now=True, verbose_name='Отправлен')
    is_correct = models.BooleanField(null=True, blank=True, verbose_name='Верно')
    points_awarded = models.IntegerField(default=0, verbose_name='Начислено очков')

    class Meta:
        verbose_name = 'Ответ'
        verbose_name_plural = 'Ответы'
        ordering = ['submitted_at', 'id']
        constraints = [
            models.UniqueConstraint(fields=['session', 'question', 'player'], name='uniq_answer_per_player'),
        ]

    def __str__(self):
        return f'{self.player.nickname}: {self.text}'
