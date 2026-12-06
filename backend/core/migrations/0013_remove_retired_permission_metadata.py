from django.db import migrations


RETIRED_TYPES = (
    ('courses', 'teachingplan'),
    ('quizzes', 'assignment'),
    ('quizzes', 'assignmentquestion'),
    ('quizzes', 'assignmentsubmission'),
    ('quizzes', 'examquestion'),
    ('quizzes', 'examtemplate'),
    ('quizzes', 'onlineexamattempt'),
    ('quizzes', 'personalizedmockexam'),
    ('quizzes', 'studentexamsubmission'),
    ('quizzes', 'teacherexam'),
    ('study_room', 'studytask'),
    ('study_room', 'weeklytask'),
    ('users', 'class'),
    ('users', 'classcourse'),
    ('users', 'elopointsledger'),
)


def remove_unused_metadata(apps, schema_editor):
    alias = schema_editor.connection.alias
    content_types = apps.get_model('contenttypes', 'ContentType').objects.using(alias)
    log_entries = apps.get_model('admin', 'LogEntry').objects.using(alias)
    group_permissions = apps.get_model('auth', 'Group').permissions.through.objects.using(alias)
    user_permissions = apps.get_model('users', 'User').user_permissions.through.objects.using(alias)

    for app_label, model in RETIRED_TYPES:
        content_type = content_types.filter(app_label=app_label, model=model).first()
        if not content_type or log_entries.filter(content_type=content_type).exists():
            continue
        permissions = apps.get_model('auth', 'Permission').objects.using(alias).filter(content_type=content_type)
        default_codes = [f'{action}_{model}' for action in ('add', 'change', 'delete', 'view')]
        if permissions.exclude(codename__in=default_codes).exists():
            continue
        if group_permissions.filter(permission__in=permissions).exists() or user_permissions.filter(permission__in=permissions).exists():
            continue
        content_type.delete(using=alias)


class Migration(migrations.Migration):
    dependencies = [
        ('core', '0012_publish_privacy_2_3'),
        ('admin', '0003_logentry_add_action_flag_choices'),
        ('courses', '0022_delete_teachingplan'),
        ('quizzes', '0053_remove_assignmentquestion_assignment_and_more'),
        ('study_room', '0011_delete_studytask'),
        ('users', '0068_remove_class_unique_class_name_per_institution_and_more'),
    ]
    operations = [migrations.RunPython(remove_unused_metadata, migrations.RunPython.noop)]
