"""Редактор квизов для ведущих: квиз → раунды → вопросы. Править можно только свои квизы."""
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count, Max
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from .forms import (
    MAX_QUIZZES_PER_USER,
    MAX_ROUNDS_PER_QUIZ,
    PptxImportForm,
    QuizForm,
    RoundForm,
    question_formset,
)
from .models import Question, Quiz, Round
from .pptx_import import PptxImportError, import_quiz
from .round_types import ROUND_TYPE_INFO, round_type_cards

# Разбор большой презентации — заметная работа для сервера: не больше стольких новых квизов в час.
IMPORTS_PER_HOUR = 10
WARNINGS_SHOWN = 8

IN_PLAY_MESSAGE = 'Сейчас по этому квизу идёт игра. Завершите её, чтобы вносить изменения.'
PENDING_MESSAGE = 'Квиз отправлен на проверку: другие ведущие увидят его после одобрения модератором.'


def _own_quiz(request, pk):
    return get_object_or_404(Quiz, pk=pk, author=request.user)


def _own_round(request, pk):
    return get_object_or_404(Round.objects.select_related('quiz'), pk=pk, quiz__author=request.user)


def in_play(quiz):
    """Идёт ли сейчас игра по квизу: менять вопросы посреди игры нельзя."""
    return quiz.sessions.filter(status='running').exists()


def _refuse_if_in_play(request, quiz):
    if in_play(quiz):
        messages.error(request, IN_PLAY_MESSAGE)
        return redirect('quiz_edit', pk=quiz.pk)
    return None


def _renumber_rounds(quiz):
    for index, round_ in enumerate(quiz.rounds.order_by('order', 'id'), start=1):
        if round_.order != index:
            Round.objects.filter(pk=round_.pk).update(order=index)


# --- Квиз --------------------------------------------------------------------

@login_required
@require_http_methods(['GET', 'POST'])
def quiz_create(request):
    form = QuizForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        if Quiz.objects.filter(author=request.user).count() >= MAX_QUIZZES_PER_USER:
            form.add_error(None, f'Можно создать не больше {MAX_QUIZZES_PER_USER} квизов.')
        else:
            quiz = form.save(commit=False)
            quiz.author = request.user
            quiz.save()
            messages.success(request, 'Квиз создан! Теперь выберите, каким будет первый раунд.')
            return redirect('round_create', quiz_pk=quiz.pk)
    # Файлы темы грузим всегда: галочка «Новогоднее оформление» сразу показывает, как это будет выглядеть.
    return render(request, 'quizzes/quiz_create.html', {
        'form': form,
        'xmas': bool(form['christmas'].value()),
        'xmas_assets': True,
    })


@login_required
@require_http_methods(['GET', 'POST'])
def quiz_import(request):
    """Квиз из презентации PowerPoint: раунды, вопросы, ответы и картинки."""
    form = PptxImportForm(request.POST or None, request.FILES or None)
    if request.method == 'POST' and form.is_valid():
        own = Quiz.objects.filter(author=request.user)
        if own.count() >= MAX_QUIZZES_PER_USER:
            form.add_error(None, f'Можно создать не больше {MAX_QUIZZES_PER_USER} квизов.')
        elif own.filter(created_at__gte=timezone.now() - timedelta(hours=1)).count() >= IMPORTS_PER_HOUR:
            form.add_error(None, 'Слишком много новых квизов за час — попробуйте позже.')
        else:
            try:
                quiz, warnings = import_quiz(form.cleaned_data['file'], request.user, form.quiz_title(),
                                             christmas=form.cleaned_data['christmas'])
            except PptxImportError as exc:
                form.add_error('file', str(exc))
            else:
                total = sum(r.questions.count() for r in quiz.rounds.all())
                messages.success(request, f'Квиз загружен: раундов {quiz.rounds.count()}, вопросов {total}. '
                                          'Проверьте названия раундов, типы и ответы.')
                for warning in warnings[:WARNINGS_SHOWN]:
                    messages.warning(request, warning)
                if len(warnings) > WARNINGS_SHOWN:
                    messages.warning(request, f'…и ещё предупреждений: {len(warnings) - WARNINGS_SHOWN}')
                return redirect('quiz_edit', pk=quiz.pk)
    return render(request, 'quizzes/quiz_import.html', {
        'form': form,
        'xmas': bool(form['christmas'].value()),
        'xmas_assets': True,      # предпросмотр темы галочкой, как при создании квиза
    })


@login_required
@require_http_methods(['GET', 'POST'])
def quiz_edit(request, pk):
    quiz = _own_quiz(request, pk)
    form = QuizForm(request.POST or None, instance=quiz)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Сохранено.')
        if {'title', 'description'} & set(form.changed_data):
            quiz.content_changed()
        if form.changed_data and quiz.is_public and quiz.moderation == Quiz.Moderation.PENDING:
            messages.info(request, PENDING_MESSAGE)
        return redirect('quiz_edit', pk=quiz.pk)

    rounds = quiz.rounds.prefetch_related('questions').annotate(questions_total=Count('questions'))
    return render(request, 'quizzes/quiz_edit.html', {
        'quiz': quiz,
        'form': form,
        'rounds': rounds,
        'problems': quiz.validation_problems(),
        'in_play': in_play(quiz),
        'can_add_round': quiz.rounds.count() < MAX_ROUNDS_PER_QUIZ,
        'xmas': quiz.christmas,
        'xmas_assets': True,
    })


@login_required
@require_http_methods(['GET', 'POST'])
def quiz_delete(request, pk):
    quiz = _own_quiz(request, pk)
    refused = _refuse_if_in_play(request, quiz)
    if refused:
        return refused
    if request.method == 'POST':
        title = quiz.title
        quiz.delete()
        messages.success(request, f'Квиз «{title}» удалён.')
        return redirect('quiz_list')
    return render(request, 'quizzes/confirm_delete.html', {
        'title': f'Удалить квиз «{quiz.title}»?',
        'details': 'Будут удалены все раунды, вопросы и история игр по этому квизу. Отменить нельзя.',
        'cancel_url': quiz.get_edit_url(),
    })


@login_required
@require_POST
def quiz_copy(request, pk):
    """Копия своего или публичного квиза — её можно править как свою."""
    source = get_object_or_404(Quiz.objects.visible_to(request.user), pk=pk)
    if Quiz.objects.filter(author=request.user).count() >= MAX_QUIZZES_PER_USER:
        messages.error(request, f'Можно создать не больше {MAX_QUIZZES_PER_USER} квизов.')
        return redirect('quiz_list')
    with transaction.atomic():
        copy = Quiz.objects.create(
            title=f'{source.title} (копия)'[:200],
            description=source.description,
            christmas=source.christmas,
            author=request.user,
            is_public=False,
        )
        for round_ in source.rounds.prefetch_related('questions'):
            questions = list(round_.questions.all())
            round_.pk = None
            round_.quiz = copy
            round_.save()
            for question in questions:
                question.pk = None
                question.round = round_
            Question.objects.bulk_create(questions)
    messages.success(request, 'Квиз скопирован — теперь это ваш квиз, его можно менять.')
    return redirect('quiz_edit', pk=copy.pk)


# --- Раунды и вопросы ----------------------------------------------------------

def _round_editor(request, quiz, round_):
    """Общая страница «раунд + его вопросы» для создания и правки."""
    is_new = round_.pk is None
    refused = _refuse_if_in_play(request, quiz) if request.method == 'POST' else None
    if refused:
        return refused

    data = request.POST if request.method == 'POST' else None
    files = request.FILES if request.method == 'POST' else None
    round_form = RoundForm(data, instance=round_, prefix='round')
    FormSet = question_formset(extra=3 if is_new else 1)
    formset = FormSet(data, files, instance=round_, prefix='q')

    if request.method == 'POST':
        round_ok = round_form.is_valid()
        # Вопросы проверяем с новым типом раунда из формы (а не с тем, что сейчас в базе),
        # чтобы, например, смена «Кнопки» на «Синхрон» требовала правильных ответов.
        for form in formset.forms:
            form.instance.round = round_form.instance
        questions_ok = formset.is_valid()
        if round_ok and questions_ok:
            with transaction.atomic():
                round_ = round_form.save(commit=False)
                if is_new:
                    round_.quiz = quiz
                    round_.order = (quiz.rounds.aggregate(m=Max('order'))['m'] or 0) + 1
                round_.save()
                formset.instance = round_
                formset.save(commit=False)
                for question in formset.deleted_objects:
                    question.delete()
                for number, form in enumerate(formset.ordered_forms, start=1):
                    question = form.instance
                    question.round = round_
                    question.order = number
                    question.save()
            messages.success(request, 'Раунд сохранён.')
            if (is_new or round_form.has_changed() or formset.has_changed()) and quiz.content_changed():
                messages.info(request, PENDING_MESSAGE)
            if 'add_more' in request.POST:
                return redirect('round_edit', pk=round_.pk)
            return redirect('quiz_edit', pk=quiz.pk)
        messages.error(request, 'Проверьте поля, отмеченные красным.')

    return render(request, 'quizzes/round_form.html', {
        'quiz': quiz,
        'round': round_,
        'is_new': is_new,
        'round_form': round_form,
        'formset': formset,
        'in_play': in_play(quiz),
        'type_info': ROUND_TYPE_INFO,
        'type_cards': round_type_cards(),
        'current_type': round_form['round_type'].value() or round_.round_type,
        'board_points': [100, 200, 300, 400, 500],
        'xmas': quiz.christmas,
    })


@login_required
@require_http_methods(['GET', 'POST'])
def round_create(request, quiz_pk):
    """Новый раунд в два шага: сначала тип (карточки), потом форма под этот тип."""
    quiz = _own_quiz(request, quiz_pk)
    if quiz.rounds.count() >= MAX_ROUNDS_PER_QUIZ:
        messages.error(request, f'В квизе может быть не больше {MAX_ROUNDS_PER_QUIZ} раундов.')
        return redirect('quiz_edit', pk=quiz.pk)
    round_type = request.GET.get('type', '')
    if request.method == 'GET' and round_type not in ROUND_TYPE_INFO:
        return render(request, 'quizzes/round_type_choose.html', {
            'quiz': quiz,
            'type_cards': round_type_cards(),
            'round_number': quiz.rounds.count() + 1,
            'xmas': quiz.christmas,
        })
    round_ = Round(quiz=quiz)
    if round_type in ROUND_TYPE_INFO:
        round_.round_type = round_type
        for name, value in ROUND_TYPE_INFO[round_type]['defaults'].items():
            setattr(round_, name, value)
    return _round_editor(request, quiz, round_)


@login_required
@require_http_methods(['GET', 'POST'])
def round_edit(request, pk):
    round_ = _own_round(request, pk)
    return _round_editor(request, round_.quiz, round_)


@login_required
@require_http_methods(['GET', 'POST'])
def round_delete(request, pk):
    round_ = _own_round(request, pk)
    quiz = round_.quiz
    refused = _refuse_if_in_play(request, quiz)
    if refused:
        return refused
    if request.method == 'POST':
        round_.delete()
        _renumber_rounds(quiz)
        messages.success(request, f'Раунд «{round_.title}» удалён.')
        return redirect('quiz_edit', pk=quiz.pk)
    return render(request, 'quizzes/confirm_delete.html', {
        'title': f'Удалить раунд «{round_.title}»?',
        'details': f'Вместе с раундом удалятся его вопросы: {round_.questions.count()}. Отменить нельзя.',
        'cancel_url': quiz.get_edit_url(),
    })


@login_required
@require_POST
def round_move(request, pk):
    round_ = _own_round(request, pk)
    quiz = round_.quiz
    refused = _refuse_if_in_play(request, quiz)
    if refused:
        return refused
    rounds = list(quiz.rounds.order_by('order', 'id'))
    index = next(i for i, r in enumerate(rounds) if r.pk == round_.pk)
    target = index - 1 if request.POST.get('direction') == 'up' else index + 1
    if 0 <= target < len(rounds):
        rounds[index], rounds[target] = rounds[target], rounds[index]
        with transaction.atomic():
            for number, item in enumerate(rounds, start=1):
                if item.order != number:
                    Round.objects.filter(pk=item.pk).update(order=number)
    return redirect('quiz_edit', pk=quiz.pk)
