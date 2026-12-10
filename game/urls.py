from django.urls import path

from . import views

urlpatterns = [
    path('', views.home, name='home'),
    path('quizzes/', views.quiz_list, name='quiz_list'),
    path('api/sessions/', views.create_session, name='create_session'),
    path('host/<uuid:session_id>/', views.host_screen, name='host_screen'),
    path('screen/<str:join_code>/', views.room_screen, name='room_screen'),
    path('join/', views.join_by_code, name='join_by_code'),
    path('join/<str:join_code>/', views.player_screen, name='player_screen'),
]
