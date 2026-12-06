from django.contrib import admin

from .models import Answer, Buzz, GameSession, Player


class PlayerInLine(admin.TabularInline):
    model = Player
    extra = 0
    fields = ('nickname', 'score', 'is_connected', 'joined_at', 'token')
    readonly_fields = ('joined_at', 'token')


@admin.register(GameSession)
class GameSessionAdmin(admin.ModelAdmin):
    list_display = ('join_code', 'quiz', 'host', 'status', 'phase', 'question_number', 'created_at')
    list_filter = ('status', 'created_at')
    readonly_fields = ('id', 'join_code', 'created_at', 'started_at', 'finished_at', 'deadline')
    inlines = [PlayerInLine]


@admin.register(Player)
class PlayerAdmin(admin.ModelAdmin):
    list_display = ('nickname', 'session', 'score', 'is_connected', 'joined_at')
    list_filter = ('session',)
    search_fields = ('nickname',)
    readonly_fields = ('token', 'joined_at')


@admin.register(Buzz)
class BuzzAdmin(admin.ModelAdmin):
    list_display = ('player', 'question', 'session', 'is_correct', 'points_awarded', 'created_at')
    list_filter = ('is_correct',)
    readonly_fields = ('created_at',)


@admin.register(Answer)
class AnswerAdmin(admin.ModelAdmin):
    list_display = ('player', 'question', 'session', 'text', 'is_correct', 'points_awarded')
    list_filter = ('is_correct',)
    search_fields = ('text', 'player__nickname')
