"""Модерация публичных квизов: жалобы ведущих, очередь проверки и решения модератора.

Правила:
- чужой публичный квиз виден другим ведущим, только когда модератор его одобрил;
- любая правка содержимого возвращает квиз на проверку (см. Quiz.content_changed);
- REPORTS_TO_HIDE жалоб от разных ведущих скрывают квиз до проверки;
- модератор — пользователь с правом quizzes.moderate_quiz (у суперпользователя оно есть всегда).
"""
import logging
from datetime import timedelta

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from .models import REPORTS_TO_HIDE, Quiz, QuizReport

logger = logging.getLogger(__name__)

MAX_REPORTS_PER_DAY = 20
moderator_required = permission_required('quizzes.moderate_quiz', raise_exception=True)


# --- Формы ---------------------------------------------------------------------

class ReportForm(forms.ModelForm):
    class Meta:
        model = QuizReport
        fields = ('reason', 'comment')
        widgets = {
            'reason': forms.RadioSelect,
            'comment': forms.Textarea(attrs={'rows': 3, 'maxlength': 500,
                                             'placeholder': 'Что именно не так (необязательно)'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['comment'].widget.attrs['class'] = 'field'
        self.fields['reason'].choices = QuizReport.Reason.choices  # без пустого варианта


class DecisionForm(forms.Form):
    action = forms.ChoiceField(choices=[('approve', 'Одобрить'), ('reject', 'Отклонить')])
    note = forms.CharField(
        label='Комментарий автору',
        required=False,
        max_length=1000,
        widget=forms.Textarea(attrs={'rows': 3, 'class': 'field',
                                     'placeholder': 'Обязателен при отклонении: что исправить'}),
    )
    fingerprint = forms.CharField(widget=forms.HiddenInput)

    def clean(self):
        data = super().clean()
        if data.get('action') == 'reject' and not (data.get('note') or '').strip():
            self.add_error('note', 'Напишите автору, что не так, — иначе он не поймёт, что исправить.')
        return data


# --- Жалобы (любой ведущий) -----------------------------------------------------

@login_required
@require_http_methods(['GET', 'POST'])
def report_quiz(request, pk):
    quiz = get_object_or_404(
        Quiz.objects.filter(is_public=True, moderation=Quiz.Moderation.APPROVED).exclude(author=request.user),
        pk=pk,
    )
    if QuizReport.objects.filter(quiz=quiz, reporter=request.user).exists():
        messages.info(request, 'Вы уже жаловались на этот квиз — модератор посмотрит.')
        return redirect('quiz_list')

    form = ReportForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        since = timezone.now() - timedelta(days=1)
        if QuizReport.objects.filter(reporter=request.user, created_at__gte=since).count() >= MAX_REPORTS_PER_DAY:
            form.add_error(None, 'Слишком много жалоб за сутки. Попробуйте завтра.')
        else:
            report = form.save(commit=False)
            report.quiz = quiz
            report.reporter = request.user
            try:
                with transaction.atomic():
                    report.save()
            except IntegrityError:  # двойное нажатие
                pass
            open_reports = quiz.reports.filter(resolved=False).values('reporter').distinct().count()
            if open_reports >= REPORTS_TO_HIDE:
                Quiz.objects.filter(pk=quiz.pk).update(moderation=Quiz.Moderation.PENDING)
                logger.warning('Квиз %s скрыт до проверки: %s жалоб', quiz.pk, open_reports)
            messages.success(request, 'Спасибо! Жалоба отправлена модераторам.')
            return redirect('quiz_list')

    return render(request, 'quizzes/report.html', {'quiz': quiz, 'form': form})


# --- Модератор ----------------------------------------------------------------------

def _open_reports_count():
    return Count('reports', filter=Q(reports__resolved=False), distinct=True)


@login_required
@moderator_required
def queue(request):
    pending = (
        Quiz.objects.awaiting_review()
        .select_related('author')
        .annotate(open_reports=_open_reports_count(), questions_total=Count('rounds__questions', distinct=True))
        .order_by('-open_reports', 'created_at')
    )
    reported = (
        Quiz.objects.filter(reports__resolved=False)
        .exclude(pk__in=pending.values('pk'))
        .select_related('author')
        .annotate(open_reports=_open_reports_count(), questions_total=Count('rounds__questions', distinct=True))
        .order_by('-open_reports')
    )
    return render(request, 'quizzes/moderation_queue.html', {
        'pending': pending,
        'reported': reported,
        'reports_to_hide': REPORTS_TO_HIDE,
    })


@login_required
@moderator_required
@require_http_methods(['GET', 'POST'])
def review(request, pk):
    quiz = get_object_or_404(Quiz.objects.select_related('author', 'moderated_by'), pk=pk)
    form = DecisionForm(request.POST or None, initial={'fingerprint': quiz.content_fingerprint()})

    if request.method == 'POST' and form.is_valid():
        if form.cleaned_data['fingerprint'] != quiz.content_fingerprint():
            messages.error(request, 'Автор изменил квиз, пока вы его смотрели. Проверьте новую версию.')
            return redirect('moderation_review', pk=quiz.pk)
        approve = form.cleaned_data['action'] == 'approve'
        with transaction.atomic():
            quiz.moderation = Quiz.Moderation.APPROVED if approve else Quiz.Moderation.REJECTED
            quiz.moderation_note = form.cleaned_data['note'].strip()
            quiz.moderated_at = timezone.now()
            quiz.moderated_by = request.user
            quiz.save(update_fields=['moderation', 'moderation_note', 'moderated_at', 'moderated_by'])
            quiz.reports.filter(resolved=False).update(resolved=True)
        _notify_author(request, quiz)
        messages.success(request, f'«{quiz.title}»: {quiz.get_moderation_display().lower()}.')
        return redirect('moderation_queue')

    rounds = quiz.rounds.prefetch_related('questions').order_by('order', 'id')
    return render(request, 'quizzes/moderation_review.html', {
        'quiz': quiz,
        'rounds': rounds,
        'reports': quiz.reports.select_related('reporter').order_by('resolved', '-created_at'),
        'form': form,
    })


def _notify_author(request, quiz):
    """Письмо автору о решении. Сбой почты не мешает модерации."""
    email = quiz.author.email
    if not email:
        return
    base = settings.PUBLIC_BASE_URL or request.build_absolute_uri('/').rstrip('/')
    link = base + reverse('quiz_edit', args=[quiz.pk])
    if quiz.moderation == Quiz.Moderation.APPROVED:
        subject = f'Sofa.net — квиз «{quiz.title}» опубликован'
        body = f'Модератор одобрил ваш квиз «{quiz.title}». Теперь его видят и могут запускать другие ведущие.'
    else:
        subject = f'Sofa.net — квиз «{quiz.title}» не прошёл проверку'
        body = (f'Модератор не одобрил публикацию квиза «{quiz.title}».\n\n'
                f'Комментарий: {quiz.moderation_note}\n\n'
                'Квиз остаётся у вас и доступен для ваших игр. Исправьте его — и он снова уйдёт на проверку.')
    if quiz.moderation_note and quiz.moderation == Quiz.Moderation.APPROVED:
        body += f'\n\nКомментарий модератора: {quiz.moderation_note}'
    try:
        send_mail(subject, f'{body}\n\n{link}\n\nSofa.net — квизы для вечеринок', None, [email])
    except Exception:
        logger.exception('Не удалось отправить письмо о модерации квиза %s', quiz.pk)


def moderation_context(request):
    """Контекстный процессор: число квизов в очереди — для ссылки в шапке у модераторов."""
    user = getattr(request, 'user', None)
    if not user or not user.is_authenticated or not user.has_perm('quizzes.moderate_quiz'):
        return {}
    pending = Quiz.objects.awaiting_review().count()
    reported = Quiz.objects.filter(reports__resolved=False).exclude(
        is_public=True, moderation=Quiz.Moderation.PENDING).distinct().count()
    return {'moderation_count': pending + reported, 'is_moderator': True}
