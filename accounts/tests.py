import re

from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase, override_settings

from game.ratelimit import WindowCounter

from . import views

PASSWORD = 'Sofa-party-2026!'


def signup_data(**overrides):
    data = {
        'username': 'newhost',
        'email': 'Host@Example.com',
        'password1': PASSWORD,
        'password2': PASSWORD,
    }
    data.update(overrides)
    return data


class SignUpTests(TestCase):
    def setUp(self):
        views.SIGNUP_LIMITER = WindowCounter(limit=10, window=3600)

    def test_page_renders_with_link_from_login(self):
        self.assertContains(self.client.get('/accounts/signup/'), 'Создать аккаунт')
        self.assertContains(self.client.get('/accounts/login/'), '/accounts/signup/')

    def test_signup_creates_user_logs_in_and_opens_quiz_creation(self):
        response = self.client.post('/accounts/signup/', signup_data())
        self.assertRedirects(response, '/quizzes/new/')
        user = User.objects.get(username='newhost')
        self.assertEqual(user.email, 'host@example.com')
        self.assertFalse(user.is_staff)
        self.assertEqual(int(self.client.session['_auth_user_id']), user.pk)

    def test_duplicate_email_is_rejected(self):
        User.objects.create_user('first', email='host@example.com', password='x')
        response = self.client.post('/accounts/signup/', signup_data())
        self.assertContains(response, 'уже зарегистрирована')
        self.assertFalse(User.objects.filter(username='newhost').exists())

    def test_weak_password_and_mismatch_are_rejected(self):
        self.client.post('/accounts/signup/', signup_data(password1='12345678', password2='12345678'))
        self.client.post('/accounts/signup/', signup_data(password2='other-Pass-123'))
        self.assertFalse(User.objects.filter(username='newhost').exists())

    def test_safe_next_is_followed_and_external_next_ignored(self):
        response = self.client.post('/accounts/signup/', signup_data(next='/quizzes/'))
        self.assertRedirects(response, '/quizzes/')
        self.client.logout()
        response = self.client.post('/accounts/signup/', signup_data(
            username='second', email='second@example.com', next='https://evil.example/'))
        self.assertRedirects(response, '/quizzes/new/')

    def test_logged_in_user_is_sent_to_quiz_list(self):
        self.client.force_login(User.objects.create_user('host', password='x'))
        self.assertRedirects(self.client.get('/accounts/signup/'), '/quizzes/')

    def test_signups_are_rate_limited_per_ip(self):
        views.SIGNUP_LIMITER = WindowCounter(limit=1, window=3600)
        for n in range(2):
            self.client.post('/accounts/signup/', signup_data(username=f'u{n}', email=f'u{n}@example.com'))
            self.client.logout()
        response = self.client.post('/accounts/signup/', signup_data(username='u9', email='u9@example.com'))
        self.assertEqual(response.status_code, 429)
        self.assertFalse(User.objects.filter(username='u9').exists())


@override_settings(PUBLIC_BASE_URL='https://sofa.example')
class PasswordResetTests(TestCase):
    def setUp(self):
        views.RESET_IP_LIMITER = WindowCounter(limit=5, window=3600)
        views.RESET_EMAIL_LIMITER = WindowCounter(limit=3, window=3600)
        self.user = User.objects.create_user('host', email='host@example.com', password='Old-pass-2026!')

    def request_link(self, email='HOST@example.com'):
        response = self.client.post('/accounts/password-reset/', {'email': email})
        self.assertRedirects(response, '/accounts/password-reset/sent/')
        return response

    def link_from_mail(self):
        self.assertEqual(len(mail.outbox), 1)
        match = re.search(r'https://sofa\.example(/accounts/reset/\S+/)', mail.outbox[0].body)
        self.assertIsNotNone(match, mail.outbox[0].body)
        return match.group(1)

    def test_login_page_links_to_reset(self):
        self.assertContains(self.client.get('/accounts/login/'), '/accounts/password-reset/')
        self.assertContains(self.client.get('/accounts/password-reset/'), 'Прислать ссылку')

    def test_full_reset_flow(self):
        self.request_link()
        message = mail.outbox[0]
        self.assertEqual(message.to, ['host@example.com'])
        self.assertIn('восстановление пароля', message.subject)
        self.assertIn('host', message.body)

        link = self.link_from_mail()
        form_page = self.client.get(link, follow=True)   # Django прячет токен из адреса редиректом
        self.assertContains(form_page, 'Новый пароль')
        set_url = form_page.redirect_chain[-1][0]
        response = self.client.post(set_url, {'new_password1': 'New-pass-2026!', 'new_password2': 'New-pass-2026!'})
        self.assertRedirects(response, '/quizzes/')
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('New-pass-2026!'))
        self.assertEqual(int(self.client.session['_auth_user_id']), self.user.pk)

        # Ссылка одноразовая.
        self.client.logout()
        self.assertContains(self.client.get(link, follow=True), 'Ссылка не работает')

    def test_unknown_email_looks_the_same_but_sends_nothing(self):
        self.request_link('nobody@example.com')
        self.assertEqual(len(mail.outbox), 0)

    def test_weak_new_password_is_rejected(self):
        self.request_link()
        form_page = self.client.get(self.link_from_mail(), follow=True)
        self.client.post(form_page.redirect_chain[-1][0], {'new_password1': '123', 'new_password2': '123'})
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('Old-pass-2026!'))

    def test_broken_link_shows_message(self):
        response = self.client.get('/accounts/reset/MQ/bad-token/')
        self.assertContains(response, 'Ссылка не работает')

    def test_link_uses_public_base_url_not_host_header(self):
        self.client.post('/accounts/password-reset/', {'email': 'host@example.com'}, HTTP_HOST='evil.example')
        self.assertNotIn('evil.example', mail.outbox[0].body)
        self.assertIn('https://sofa.example/accounts/reset/', mail.outbox[0].body)

    def test_emails_per_address_are_limited(self):
        for _ in range(5):
            self.request_link()
        self.assertEqual(len(mail.outbox), 3)

    def test_requests_per_ip_are_limited(self):
        for n in range(5):
            self.client.post('/accounts/password-reset/', {'email': f'x{n}@example.com'})
        response = self.client.post('/accounts/password-reset/', {'email': 'host@example.com'})
        self.assertEqual(response.status_code, 429)
        self.assertEqual(len(mail.outbox), 0)