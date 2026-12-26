"""Reserve a client operation before inference. Save its receipt with the domain write."""
from contextlib import contextmanager
from hashlib import sha256
import json

from django.utils import timezone
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.fields import UUIDField

from users.learning import AI_RESERVATION_TTL
from .models import WorkbenchReceipt


class Processing(APIException):
    status_code = 409
    default_detail = {'status': 'pending'}


@contextmanager
def operation(request, project_id):
    value = request.data.get('request_id')
    if value is None:
        yield None
        return
    request_id = UUIDField().run_validation(value)
    payload = [request.user.pk, request.path, request.data]
    digest = sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    rows = WorkbenchReceipt.objects.filter(project_id=project_id, request_id=request_id)
    rows.filter(result__isnull=True, created_at__lt=timezone.now() - AI_RESERVATION_TTL).delete()
    receipt, created = WorkbenchReceipt.objects.get_or_create(
        project_id=project_id, request_id=request_id, defaults={'fingerprint': digest})
    if receipt.fingerprint != digest:
        raise ValidationError({'request_id': '提交内容已变更。'})
    if not created and receipt.result is None:
        raise Processing()
    try:
        yield receipt
    finally:
        if created:
            rows.filter(pk=receipt.pk, result__isnull=True).delete()


def complete(receipt, result):
    if receipt and not WorkbenchReceipt.objects.filter(pk=receipt.pk, result__isnull=True).update(result=result):
        raise ValidationError('本次提交已失效，请重试。')
