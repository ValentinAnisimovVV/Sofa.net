from django import forms
from django.contrib import admin
from django.db import models
from django.utils import timezone
from django.utils.html import format_html, format_html_join

from .models import Question, Quiz, QuizReport, Round


@admin.register(QuizReport)
class QuizReportAdmin(admin.ModelAdmin):
    list_display = ('quiz', 'reason', 'reporter', 'created_at', 'resolved')
    list_filter = ('resolved', 'reason')
    search_fields = ('quiz__title', 'comment')
    raw_id_fields = ('quiz', 'reporter')


class QuestionInLine(admin.StackedInline):
    """Вопросы раунда: компактная стопка полей (в таблицу 7 колонок не помещаются)."""
    model = Question
    extra = 1
    fieldsets = (
        (None, {'fields': (
            ('order', 'category', 'points', 'time_limit'),
            'text',
            'image',
            ('correct_answer', 'acceptable_answers'),
            'explanation',
        )}),
    )
    formfield_overrides = {
        models.TextField: {'widget': forms.Textarea(attrs={'rows': 3})},
        models.JSONField: {'widget': forms.Textarea(attrs={'rows': 2})},
    }


class RoundInLine(admin.StackedInline):
    model = Round
    extra = 1


@admin.register(Quiz)
class QuizAdmin(admin.ModelAdmin):
    list_display = ('title', 'author', 'is_public', 'moderation', 'created_at')
    list_filter = ('is_public', 'moderation', 'created_at')
    search_fields = ('title', 'description')
    readonly_fields = ('readiness', 'moderated_at', 'moderated_by')
    inlines = [RoundInLine]
    actions = ['approve', 'reject_hide']

    @admin.action(description='Одобрить (опубликовать) выбранные квизы', permissions=['moderate'])
    def approve(self, request, queryset):
        self._decide(request, queryset, Quiz.Moderation.APPROVED)

    @admin.action(description='Отклонить (скрыть) выбранные квизы', permissions=['moderate'])
    def reject_hide(self, request, queryset):
        self._decide(request, queryset, Quiz.Moderation.REJECTED)

    def _decide(self, request, queryset, status):
        count = queryset.update(moderation=status, moderated_at=timezone.now(), moderated_by=request.user)
        QuizReport.objects.filter(quiz__in=queryset, resolved=False).update(resolved=True)
        self.message_user(request, f'Готово: {count}. Для отзыва автору используйте страницу /moderation/.')

    def has_moderate_permission(self, request):
        return request.user.has_perm('quizzes.moderate_quiz')

    def get_changeform_initial_data(self, request):
        initial = super().get_changeform_initial_data(request)
        initial.setdefault('author', request.user.pk)  # автор по умолчанию — текущий пользователь
        return initial

    @admin.display(description='Готовность к игре')
    def readiness(self, obj):
        if obj is None or obj.pk is None:
            return 'Сохраните квиз, чтобы увидеть проверку'
        problems = obj.validation_problems()
        if not problems:
            return 'Всё в порядке: квиз можно запускать'
        return format_html(
            '<ul style="margin:0">{}</ul>',
            format_html_join('', '<li>{}</li>', ((p,) for p in problems)),
        )


@admin.register(Round)
class RoundAdmin(admin.ModelAdmin):
    list_display = ('title', 'quiz', 'round_type', 'order', 'time_limit', 'points')
    list_filter = ('round_type', 'quiz')
    inlines = [QuestionInLine]


@admin.register(Question)
class QuestionAdmin(admin.ModelAdmin):
    list_display = ('text', 'round', 'order', 'correct_answer', 'points')
    list_filter = ('round',)
    search_fields = ('text', 'correct_answer')
