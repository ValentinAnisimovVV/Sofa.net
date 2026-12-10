from django import forms
from django.contrib.auth.forms import PasswordResetForm, SetPasswordForm, UserCreationForm
from django.contrib.auth.models import User


class ResetRequestForm(PasswordResetForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['email'].label = 'Электронная почта'
        self.fields['email'].widget.attrs.update({'class': 'field', 'autofocus': True})


class SetNewPasswordForm(SetPasswordForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs['class'] = 'field'


class SignUpForm(UserCreationForm):
    """Регистрация ведущего: имя, почта и пароль."""
    email = forms.EmailField(
        label='Электронная почта',
        help_text='Понадобится, чтобы восстановить доступ.',
    )

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ('username', 'email')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['username'].help_text = 'Латиница, цифры и символы @ . + - _ (до 150 знаков).'
        autocomplete = {
            'username': 'username',
            'email': 'email',
            'password1': 'new-password',
            'password2': 'new-password',
        }
        for name, field in self.fields.items():
            field.widget.attrs.update({'class': 'field', 'autocomplete': autocomplete.get(name, 'off')})
        self.fields['username'].widget.attrs['autofocus'] = True

    def clean_email(self):
        email = self.cleaned_data['email'].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError('Эта почта уже зарегистрирована. Попробуйте войти.')
        return email
