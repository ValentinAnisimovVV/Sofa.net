from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth import views as auth_views
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from game.ratelimit import WindowCounter

from .forms import ResetRequestForm, SignUpForm, SetNewPasswordForm

# Лимиты в памяти процесса.
SIGNUP_LIMITER = WindowCounter(limit=10, window=3600)        # регистраций с одного IP в час
RESET_IP_LIMITER = WindowCounter(limit=5, window=3600)       # запросов сброса с одного IP в час
RESET_EMAIL_LIMITER = WindowCounter(limit=3, window=3600)    # писем на один адрес в час


def client_ip(request):
    """IP клиента. За обратным прокси берём адрес, который прокси дописал последним."""
    if getattr(settings, 'SECURE_PROXY_SSL_HEADER', None):
        forwarded = [ip.strip() for ip in request.META.get('HTTP_X_FORWARDED_FOR', '').split(',') if ip.strip()]
        if forwarded:
            return forwarded[-1]
    return request.META.get('REMOTE_ADDR', '')


def _safe_next(request):
    target = request.POST.get('next') or request.GET.get('next') or ''
    if target and url_has_allowed_host_and_scheme(target, {request.get_host()}, request.is_secure()):
        return target
    return ''


@sensitive_post_parameters()     # почта и пароль не попадают в отчёты об ошибках
@require_http_methods(['GET', 'POST'])
def signup(request):
    if request.user.is_authenticated:
        return redirect('quiz_list')

    form = SignUpForm(request.POST or None)
    limited = False
    if request.method == 'POST':
        limited = SIGNUP_LIMITER.over_limit(client_ip(request))
        if limited:
            form.add_error(None, 'Слишком много регистраций с вашего адреса. Попробуйте через час.')
        elif form.is_valid():
            SIGNUP_LIMITER.hit(client_ip(request))
            user = form.save()
            login(request, user, backend='django.contrib.auth.backends.ModelBackend')
            messages.success(request, f'Добро пожаловать, {user.username}! Создайте первый квиз.')
            return redirect(_safe_next(request) or 'quiz_create')

    return render(request, 'registration/signup.html', {
        'form': form,
        'next': _safe_next(request),
    }, status=429 if limited else 200)


class PasswordResetView(auth_views.PasswordResetView):
    """Запрос письма со ссылкой. Ответ одинаковый, есть такая почта или нет."""
    form_class = ResetRequestForm
    template_name = 'registration/password_reset_form.html'
    email_template_name = 'registration/password_reset_email.txt'
    subject_template_name = 'registration/password_reset_subject.txt'
    success_url = reverse_lazy('password_reset_done')

    def post(self, request, *args, **kwargs):
        if RESET_IP_LIMITER.hit(client_ip(request)):
            form = self.get_form()
            form.is_valid()
            form.add_error(None, 'Слишком много запросов с вашего адреса. Попробуйте через час.')
            return self.render_to_response(self.get_context_data(form=form), status=429)
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        # Не заваливаем письмами один адрес; снаружи это неотличимо от обычной отправки.
        if RESET_EMAIL_LIMITER.hit(form.cleaned_data['email'].lower()):
            return redirect(self.success_url)
        # Ссылку строим от PUBLIC_BASE_URL, а не от заголовка Host запроса (его можно подделать).
        base = settings.PUBLIC_BASE_URL or self.request.build_absolute_uri('/').rstrip('/')
        self.extra_email_context = {'base_url': base}
        return super().form_valid(form)


class PasswordResetConfirmView(auth_views.PasswordResetConfirmView):
    form_class = SetNewPasswordForm
    template_name = 'registration/password_reset_confirm.html'
    success_url = reverse_lazy('quiz_list')
    post_reset_login = True
    post_reset_login_backend = 'django.contrib.auth.backends.ModelBackend'

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, 'Пароль изменён — вы вошли в аккаунт.')
        return response
