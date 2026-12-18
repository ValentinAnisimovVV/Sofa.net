from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('quizzes', '0009_round_wrong_penalty'),
    ]

    operations = [
        migrations.AddField(
            model_name='quiz',
            name='christmas',
            field=models.BooleanField(default=False, verbose_name='Новогоднее оформление'),
        ),
    ]
