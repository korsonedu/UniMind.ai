from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('quizzes', '0066_misconception_mirror_attempt')]

    operations = [
        migrations.AddField(
            model_name='quizexam',
            name='mastery_assistance',
            field=models.CharField(max_length=16, null=True, editable=False),
        ),
    ]
