"""
URL configuration for myproject project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
"""
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import path, include
from django.views.generic import TemplateView

from myproject.health import healthz

admin.site.site_header = 'Sofa.net'
admin.site.site_title = 'Sofa.net — управление'
admin.site.index_title = 'Квизы и игры'

urlpatterns = [
    path('healthz/', healthz, name='healthz'),     # для внешнего мониторинга доступности
    path('robots.txt', TemplateView.as_view(template_name='robots.txt', content_type='text/plain; charset=utf-8')),
    path('sitemap.xml', TemplateView.as_view(template_name='sitemap.xml', content_type='application/xml')),
    path('privacy/', TemplateView.as_view(template_name='legal/privacy.html'), name='privacy'),
    path('terms/', TemplateView.as_view(template_name='legal/terms.html'), name='terms'),
    path('admin/', admin.site.urls),
    path('accounts/', include('accounts.urls')),     # вход, выход, регистрация ведущих
    path('', include('quizzes.urls')),               # редактор квизов
    path('', include('game.urls')),
]

# Картинки вопросов (в режиме разработки; в боевом режиме их раздаёт веб-сервер).
urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
