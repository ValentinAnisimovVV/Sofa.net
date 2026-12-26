from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('quizzes', '0010_quiz_christmas'),
    ]

    operations = [
        migrations.AddField(
            model_name='question',
            name='explanation',
            field=models.TextField(
                blank=True,
                help_text='Для «Правда или миф»: почему это правда или миф. Игроки увидят его после ответа.',
                max_length=500,
                verbose_name='Пояснение',
            ),
        ),
    ]
