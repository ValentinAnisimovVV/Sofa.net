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
        if isinstance(widget, (forms.CheckboxInput, forms.ClearableFileInput, forms.RadioSelect)):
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


# Одна и та же галочка — в настройках квиза и в импорте презентации.
CHRISTMAS_LABEL = ('🎄 Новогоднее оформление — снег, гирлянда, праздничные цвета и звуки '
                   'в редакторе и во время игры')
CHRISTMAS_HELP = 'Можно включить или выключить в любой момент, вопросы от этого не меняются.'


class QuizForm(forms.ModelForm):
    class Meta:
        model = Quiz
        fields = ('title', 'description', 'christmas', 'is_public')
        labels = {
            'title': 'Название квиза',
            'christmas': CHRISTMAS_LABEL,
            'is_public': 'Публичный — после проверки модератором другие ведущие смогут '
                         'запустить его или скопировать себе',
        }
        help_texts = {
            'title': 'Его увидят игроки на экране и в телефонах.',
            'christmas': CHRISTMAS_HELP,
        }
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
    christmas = forms.BooleanField(label=CHRISTMAS_LABEL, required=False, help_text=CHRISTMAS_HELP)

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
            'round_type': forms.RadioSelect,
            'time_limit': forms.NumberInput(attrs={'min': 1, 'max': 600}),
            'points': forms.NumberInput(attrs={'min': 0, 'max': 10000}),
        }
        labels = {
            'time_limit': 'Секунд на вопрос',
            'points': 'Очков за верный ответ',
            'wrong_penalty': 'Штраф за неверный ответ — вычитать очки вопроса',
        }
        help_texts = {
            'time_limit': 'Можно поменять у отдельного вопроса.',
            'points': 'Можно поменять у отдельного вопроса.',
            'wrong_penalty': 'В классической «Своей игре» штраф есть.',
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
        fields = ('category', 'text', 'image', 'correct_answer', 'acceptable_answers', 'explanation',
                  'points', 'time_limit')
        widgets = {
            'category': forms.TextInput(attrs={'placeholder': 'Например, «Мемы»'}),
            'text': forms.Textarea(attrs={'rows': 2, 'placeholder': 'Текст вопроса или эмодзи-ребус'}),
            'correct_answer': forms.TextInput(attrs={'placeholder': 'Правильный ответ'}),
            'explanation': forms.Textarea(attrs={
                'rows': 2, 'placeholder': 'Например: первую ёлку нарядили в Риге в 1510 году',
            }),
            'points': forms.NumberInput(attrs={'min': 0, 'max': 10000, 'placeholder': 'как в раунде'}),
            'time_limit': forms.NumberInput(attrs={'min': 1, 'max': 600, 'placeholder': 'как в раунде'}),
        }
        labels = {'category': 'Тема', 'text': 'Вопрос', 'points': 'Очки', 'time_limit': 'Секунд',
                  'explanation': 'Пояснение: почему это правда или миф'}
        help_texts = {'category': '', 'points': '', 'time_limit': '',
                      'explanation': 'Необязательно. Игроки увидят его вместе с правильным ответом.'}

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
