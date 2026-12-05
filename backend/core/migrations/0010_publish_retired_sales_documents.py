from pathlib import Path
from zoneinfo import ZoneInfo

from django.db import migrations
from django.utils import timezone


def publish_documents(apps, schema_editor):
    documents = apps.get_model('core', 'LegalDocument').objects.using(schema_editor.connection.alias)
    directory = Path(__file__).resolve().parents[1] / 'legal_documents'
    effective_date = timezone.localdate(timezone=ZoneInfo('Asia/Shanghai'))
    for kind, version, title, prior_versions in (
        ('terms', '2.3', '用户协议', ('1.0', '2.0', '2.1', '2.2')),
        ('privacy', '2.1', '隐私政策', ('1.0', '2.0')),
    ):
        versions = documents.filter(doc_type=kind)
        active = versions.filter(is_active=True)
        if versions.filter(version=version).exists() or active.exclude(version__in=prior_versions).exists():
            continue
        content = (directory / f'{kind}-{version}.html').read_text(encoding='utf-8').strip()
        versions.create(doc_type=kind, version=version, title=title, content=content, effective_date=effective_date)
        active.filter(version__in=prior_versions).update(is_active=False)


class Migration(migrations.Migration):
    dependencies = [('core', '0009_publish_terms_2_2'), ('users', '0091_retire_ai_addon_sales')]
    operations = [migrations.RunPython(publish_documents, migrations.RunPython.noop)]
