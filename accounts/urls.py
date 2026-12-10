from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

urlpatterns = [
    # Страница админки пускает только staff, а ведущим достаточно обычной учётной записи.
    path('login/', auth_views.LoginView.as_view(redirect_authenticated_user=True), name='login'),
    path('logout/', auth_views.LogoutView.as_view(), name='logout'),
    path('signup/', views.signup, name='signup'),
    # Восстановление пароля: почта → письмо со ссылкой → новый пароль.
    path('password-reset/', views.PasswordResetView.as_view(), name='password_reset'),
    path('password-reset/sent/', auth_views.PasswordResetDoneView.as_view(
        template_name='registration/password_reset_done.html'), name='password_reset_done'),
    path('reset/<uidb64>/<token>/', views.PasswordResetConfirmView.as_view(), name='password_reset_confirm'),
]
