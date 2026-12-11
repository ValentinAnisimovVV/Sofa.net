"""Переводит уже загруженные квизы на новые типы раундов.

- «Кнопка», где у всех вопросов текст вида «Категория за 200. Вопрос» (так раньше
  импортировалась «Своя игра» из презентации) → «Своя игра (табло)»: категория уходит
  в отдельное поле, цена — в очки.
- «Синхрон», где все ответы «Правда»/«Миф» → «Правда или миф (флажки)».
"""
import re

from django.db import migrations

BOARD_TEXT_RE = re.compile(r'^(.{1,100}?) за (\d{1,5})\.\s+(.+)$', re.S)
TRUE_FALSE_WORDS = {'правда', 'миф', 'ложь', 'да', 'нет'}


def _norm(value):
    return ' '.join((value or '').lower().replace('ё', 'е').strip(' .!').split())


def forwards(apps, schema_editor):
    Round = apps.get_model('quizzes', 'Round')
    Question = apps.get_model('quizzes', 'Question')

    for round_ in Round.objects.filter(round_type='buzzer'):
        questions = list(Question.objects.filter(round=round_))
        matches = [BOARD_TEXT_RE.match(q.text or '') for q in questions]
        if not questions or not all(matches):
            continue
        for q, m in zip(questions, matches):
            q.category = m.group(1).strip()[:100]
            q.text = m.group(3).strip()
            if q.points is None:
                q.points = min(int(m.group(2)), 10000)
            q.save(update_fields=['category', 'text', 'points'])
        round_.round_type = 'board'
        round_.save(update_fields=['round_type'])

    for round_ in Round.objects.filter(round_type='sync'):
        answers = [_norm(a) for a in Question.objects.filter(round=round_).values_list('correct_answer', flat=True)]
        if answers and all(a in TRUE_FALSE_WORDS for a in answers):
            round_.round_type = 'truefalse'
            round_.save(update_fields=['round_type'])


class Migration(migrations.Migration):

    dependencies = [
        ('quizzes', '0007_question_category_alter_round_round_type'),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
