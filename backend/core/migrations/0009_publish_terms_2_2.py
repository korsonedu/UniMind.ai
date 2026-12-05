from pathlib import Path
from zoneinfo import ZoneInfo

from django.db import migrations
from django.utils import timezone


def publish_terms(apps, schema_editor):
    LegalDocument = apps.get_model('core', 'LegalDocument')
    terms = LegalDocument.objects.using(schema_editor.connection.alias).filter(doc_type='terms')
    prior_versions = ('1.0', '2.0', '2.1')
    current = terms.filter(is_active=True).order_by('-effective_date', '-pk').first()
    if terms.filter(version='2.2').exists() or (current and current.version not in prior_versions):
        return

    content = (Path(__file__).resolve().parents[1] / 'legal_documents' / 'terms-2.2.html').read_text(encoding='utf-8').strip()
    terms.create(doc_type='terms', version='2.2', title='用户协议', content=content,
                 effective_date=timezone.localdate(timezone=ZoneInfo('Asia/Shanghai')))
    terms.filter(version__in=prior_versions, is_active=True).update(is_active=False)


class Migration(migrations.Migration):
    dependencies = [('core', '0008_remove_npssurvey')]
    operations = [migrations.RunPython(publish_terms, migrations.RunPython.noop)]
