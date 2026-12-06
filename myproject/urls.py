"""
URL configuration for myproject project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
"""
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import path, include

admin.site.site_header = 'Sofa.net'
admin.site.site_title = 'Sofa.net — управление'
admin.site.index_title = 'Квизы и игры'

urlpatterns = [
    path('admin/', admin.site.urls),
    # Вход для ведущих. Страница админки пускает только staff, а ведущим достаточно обычной учётной записи.
    path('accounts/login/', auth_views.LoginView.as_view(), name='login'),
    path('accounts/logout/', auth_views.LogoutView.as_view(), name='logout'),
    path('', include('game.urls')),
]

# Картинки вопросов, загруженные через админку (в режиме разработки).
urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
