from django import forms
from django.contrib import admin
from django.db import models
from django.utils.html import format_html, format_html_join

from .models import Question, Quiz, Round


class QuestionInLine(admin.StackedInline):
    """Вопросы раунда: компактная стопка полей (в таблицу 7 колонок не помещаются)."""
    model = Question
    extra = 1
    fieldsets = (
        (None, {'fields': (
            ('order', 'points', 'time_limit'),
            'text',
            'image',
            ('correct_answer', 'acceptable_answers'),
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
    list_display = ('title', 'author', 'is_public', 'created_at')
    list_filter = ('is_public', 'created_at')
    search_fields = ('title', 'description')
    readonly_fields = ('readiness',)
    inlines = [RoundInLine]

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
