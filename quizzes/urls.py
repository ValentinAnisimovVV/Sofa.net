from django.urls import path

from . import moderation, views

urlpatterns = [
    path('quizzes/<int:pk>/report/', moderation.report_quiz, name='quiz_report'),
    path('moderation/', moderation.queue, name='moderation_queue'),
    path('moderation/<int:pk>/', moderation.review, name='moderation_review'),
    path('quizzes/new/', views.quiz_create, name='quiz_create'),
    path('quizzes/import/', views.quiz_import, name='quiz_import'),
    path('quizzes/<int:pk>/edit/', views.quiz_edit, name='quiz_edit'),
    path('quizzes/<int:pk>/delete/', views.quiz_delete, name='quiz_delete'),
    path('quizzes/<int:pk>/copy/', views.quiz_copy, name='quiz_copy'),
    path('quizzes/<int:quiz_pk>/rounds/new/', views.round_create, name='round_create'),
    path('rounds/<int:pk>/edit/', views.round_edit, name='round_edit'),
    path('rounds/<int:pk>/delete/', views.round_delete, name='round_delete'),
    path('rounds/<int:pk>/move/', views.round_move, name='round_move'),
]
