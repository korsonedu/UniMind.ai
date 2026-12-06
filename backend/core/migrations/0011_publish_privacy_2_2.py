from pathlib import Path
from zoneinfo import ZoneInfo

from django.db import migrations
from django.utils import timezone


def publish_privacy(apps, schema_editor):
    LegalDocument = apps.get_model('core', 'LegalDocument')
    privacy = LegalDocument.objects.using(schema_editor.connection.alias).filter(doc_type='privacy')
    prior_versions = ('1.0', '2.0', '2.1')
    active = privacy.filter(is_active=True)
    if privacy.filter(version='2.2').exists() or active.exclude(version__in=prior_versions).exists():
        return
    content = (Path(__file__).resolve().parents[1] / 'legal_documents' / 'privacy-2.2.html').read_text(encoding='utf-8').strip()
    privacy.create(version='2.2', doc_type='privacy', title='隐私政策', content=content,
                   effective_date=timezone.localdate(timezone=ZoneInfo('Asia/Shanghai')))
    active.filter(version__in=prior_versions).update(is_active=False)


class Migration(migrations.Migration):
    dependencies = [('core', '0010_publish_retired_sales_documents')]
    operations = [migrations.RunPython(publish_privacy, migrations.RunPython.noop)]
