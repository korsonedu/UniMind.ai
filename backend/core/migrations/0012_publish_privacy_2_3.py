from pathlib import Path
from zoneinfo import ZoneInfo

from django.db import migrations
from django.utils import timezone


def publish_privacy(apps, schema_editor):
    documents = apps.get_model('core', 'LegalDocument').objects.using(schema_editor.connection.alias)
    privacy = documents.filter(doc_type='privacy')
    supported_prior_versions = ('1.0', '2.0', '2.1', '2.2')
    active = privacy.filter(is_active=True)
    if privacy.filter(version='2.3').exists() or active.exclude(version__in=supported_prior_versions).exists():
        return
    directory = Path(__file__).resolve().parents[1] / 'legal_documents'
    content = (directory / 'privacy-2.3.html').read_text(encoding='utf-8').strip()
    privacy.create(version='2.3', doc_type='privacy', title='隐私政策', content=content,
                   effective_date=timezone.localdate(timezone=ZoneInfo('Asia/Shanghai')))
    active.filter(version__in=supported_prior_versions).update(is_active=False)


class Migration(migrations.Migration):
    dependencies = [('core', '0011_publish_privacy_2_2')]
    operations = [migrations.RunPython(publish_privacy, migrations.RunPython.noop)]
