from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('quizzes', '0062_seed_core_misconception_catalog'),
    ]

    operations = [
        migrations.AddField(
            model_name='question',
            name='additional_knowledge_points',
            field=models.ManyToManyField(blank=True, related_name='additional_questions',
                                         to='quizzes.knowledgepoint', verbose_name='附加考点'),
        ),
        migrations.AddField(
            model_name='examquestionresult',
            name='mastery_knowledge_point_ids',
            field=models.JSONField(blank=True, editable=False, null=True),
        ),
    ]
