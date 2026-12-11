from django import forms
from django.forms import BaseInlineFormSet, inlineformset_factory

from .models import Question, Quiz, Round

IMAGE_MAX_BYTES = 5 * 1024 * 1024          # 5 МБ на картинку
MAX_QUESTIONS_PER_ROUND = 100
MAX_ROUNDS_PER_QUIZ = 30
MAX_QUIZZES_PER_USER = 200
PPTX_MAX_BYTES = 100 * 1024 * 1024         # презентация с картинками; nginx пропускает столько же


def _style(form):
    """Единый вид полей: класс .field для текстовых полей и списков."""
    for field in form.fields.values():
        widget = field.widget
        if isinstance(widget, (forms.CheckboxInput, forms.ClearableFileInput)):
            continue
        widget.attrs.setdefault('class', 'field')


class LinesField(forms.CharField):
    """Список строк, по одной в строке textarea. Хранится как JSON-список."""
    widget = forms.Textarea(attrs={'rows': 2})

    def prepare_value(self, value):
        if isinstance(value, list):
            return '\n'.join(str(v) for v in value)
        return value

    def to_python(self, value):
        if isinstance(value, list):
            return value
        text = super().to_python(value) or ''
        lines = []
        for line in text.splitlines():
            line = line.strip()
            if line and line not in lines:
                lines.append(line)
        return lines

    def has_changed(self, initial, data):
        # У пустой новой формы initial = None, а пустое поле даёт [] — это не изменение.
        return self.to_python(initial or []) != self.to_python(data)

    def validate(self, value):
        if self.required and not value:
            raise forms.ValidationError(self.error_messages['required'], code='required')
        for line in value:
            if len(line) > 300:
                raise forms.ValidationError('Каждый вариант — не длиннее 300 символов.')
        if len(value) > 30:
            raise forms.ValidationError('Не больше 30 вариантов ответа.')


class QuizForm(forms.ModelForm):
    class Meta:
        model = Quiz
        fields = ('title', 'description', 'is_public')
        labels = {'is_public': 'Публичный — после проверки модератором другие ведущие смогут '
                               'запустить его или скопировать себе'}
        widgets = {
            'title': forms.TextInput(attrs={'placeholder': 'Например, «Новогодний квиз»'}),
            'description': forms.Textarea(attrs={'rows': 2, 'placeholder': 'Пара слов о квизе (необязательно)'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _style(self)


class PptxImportForm(forms.Form):
    file = forms.FileField(
        label='Презентация PowerPoint (.pptx)',
        help_text='До 100 МБ. Старый формат .ppt сначала сохраните в PowerPoint как .pptx.',
        widget=forms.FileInput(attrs={
            'accept': '.pptx,application/vnd.openxmlformats-officedocument.presentationml.presentation',
        }),
    )
    title = forms.CharField(
        label='Название квиза',
        max_length=200,
        required=False,
        help_text='Пусто — возьмём имя файла.',
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _style(self)

    def clean_file(self):
        file = self.cleaned_data['file']
        if not file.name.lower().endswith('.pptx'):
            raise forms.ValidationError('Нужен файл .pptx. Старый .ppt сохраните в PowerPoint как .pptx.')
        if file.size > PPTX_MAX_BYTES:
            raise forms.ValidationError('Файл больше 100 МБ — уменьшите картинки в презентации.')
        return file

    def quiz_title(self):
        title = self.cleaned_data.get('title', '').strip()
        if title:
            return title
        name = self.cleaned_data['file'].name.rsplit('/', 1)[-1].rsplit('\\', 1)[-1]
        return name[:-5].replace('_', ' ').strip() or 'Квиз из презентации'


class RoundForm(forms.ModelForm):
    class Meta:
        model = Round
        fields = ('title', 'round_type', 'time_limit', 'points', 'wrong_penalty')
        widgets = {
            'title': forms.TextInput(attrs={'placeholder': 'Например, «Разминка»'}),
            'time_limit': forms.NumberInput(attrs={'min': 1, 'max': 600}),
            'points': forms.NumberInput(attrs={'min': 0, 'max': 10000}),
        }
        help_texts = {
            'round_type': 'Кнопка — кто первый нажал, тот и отвечает вслух, ведущий решает «верно/неверно». '
                          'Своя игра — табло «категория × цена»: игрок выбирает вопрос с телефона, '
                          'отвечает кнопкой; очки вопроса = цена. '
                          'Правда или миф — игроки поднимают флажок «Правда» или «Миф» (можно рискнуть ×2). '
                          'В остальных типах игроки пишут ответ, он проверяется автоматически.',
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _style(self)

    def clean_time_limit(self):
        value = self.cleaned_data['time_limit']
        if value > 600:
            raise forms.ValidationError('Не больше 600 секунд.')
        return value


class QuestionForm(forms.ModelForm):
    acceptable_answers = LinesField(
        label='Другие верные варианты',
        required=False,
        help_text='По одному в строке. Регистр, «ё» и знаки препинания не важны.',
    )

    class Meta:
        model = Question
        fields = ('category', 'text', 'image', 'correct_answer', 'acceptable_answers', 'points', 'time_limit')
        widgets = {
            'category': forms.TextInput(attrs={'placeholder': 'Только для «Своей игры», например «Мемы»'}),
            'text': forms.Textarea(attrs={'rows': 2, 'placeholder': 'Текст вопроса или эмодзи-ребус'}),
            'correct_answer': forms.TextInput(attrs={'placeholder': 'Правильный ответ'}),
            'points': forms.NumberInput(attrs={'min': 0, 'max': 10000, 'placeholder': 'как в раунде'}),
            'time_limit': forms.NumberInput(attrs={'min': 1, 'max': 600, 'placeholder': 'как в раунде'}),
        }
        labels = {'points': 'Очки', 'time_limit': 'Секунд'}
        help_texts = {'points': '', 'time_limit': ''}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _style(self)
        self.fields['image'].widget.attrs['accept'] = 'image/*'

    def clean_image(self):
        image = self.cleaned_data.get('image')
        if image and getattr(image, 'size', 0) > IMAGE_MAX_BYTES:
            raise forms.ValidationError('Картинка больше 5 МБ — уменьшите её.')
        return image

    def clean_time_limit(self):
        value = self.cleaned_data.get('time_limit')
        if value is not None and value > 600:
            raise forms.ValidationError('Не больше 600 секунд.')
        return value


class BaseQuestionFormSet(BaseInlineFormSet):
    def add_fields(self, form, index):
        super().add_fields(form, index)
        if 'ORDER' in form.fields:
            form.fields['ORDER'].label = '№'
            form.fields['ORDER'].widget.attrs.update({'class': 'field order-input', 'min': 1})
        if 'DELETE' in form.fields:
            form.fields['DELETE'].label = 'Удалить вопрос'


def question_formset(extra):
    return inlineformset_factory(
        Round,
        Question,
        form=QuestionForm,
        formset=BaseQuestionFormSet,
        extra=extra,
        can_delete=True,
        can_order=True,
        max_num=MAX_QUESTIONS_PER_ROUND,
        validate_max=True,
    )
