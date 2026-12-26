import re
import json
import time
from pathlib import Path
from uuid import UUID

from django.db import transaction
from django.core.cache import cache
from django.http import Http404
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from .models import WORKBENCH_SOURCE_PREFIX, ProjectSource
from .serializers_workbench import UPLOAD_FORMATS, ProjectSourceUploadSerializer
from .services.facts.workbench_ingest import dispatch_project_source_processing
from .services.runtime.project_file_tools import PROGRESS_TTL, file_request_key
from .views_workbench import ProjectSourceView
from users.models import AIUsageReservation


def valid_digest(value):
    return isinstance(value, str) and re.fullmatch(r'[0-9a-f]{64}', value) is not None


class ProjectLocalFolderView(ProjectSourceView):
    def post(self, request, pk):
        self.require_personal_space()
        try:
            folder_id = UUID(str(request.data.get('folder_id')))
        except ValueError:
            raise ValidationError({'folder_id': '无效的本地文件夹标识。'}) from None
        action = request.data.get('action')

        with transaction.atomic():
            project = self.get_project(pk, for_update=True)
            sources = project.workbench_sources.filter(user=request.user)
            if action in ('link', 'unlink'):
                if project.local_folder_id == folder_id or action == 'link':
                    if project.local_folder_id and (action == 'unlink' or project.local_folder_id != folder_id):
                        sources.filter(external_key__startswith=f'local:{project.local_folder_id}:').delete()
                    project.local_folder_id = folder_id if action == 'link' else None
                    project.save(update_fields=['local_folder_id'])
                return Response(status=status.HTTP_204_NO_CONTENT)
            if project.local_folder_id != folder_id:
                return Response({'detail': '项目关联的文件夹已变更。'}, status=status.HTTP_409_CONFLICT)

            key = request.data.get('file_key')
            revision = request.data.get('revision')
            if not valid_digest(key) or not valid_digest(revision):
                raise ValidationError({'file_key': '无效的本地文件标识或版本。'})
            external_key = f'local:{folder_id}:{key}'
            source = sources.select_for_update().filter(external_key=external_key).first()
            if action == 'remove':
                if source and source.metadata.get('local_revision') == revision:
                    source.delete()
                return Response(status=status.HTTP_204_NO_CONTENT)
            if action != 'upsert':
                raise ValidationError({'action': '不支持的关联资料操作。'})
            if source and source.metadata.get('local_revision') == revision:
                return Response(self.source_summary(source))
            if source and source.metadata.get('local_revision') != request.data.get('previous_revision'):
                return Response({'detail': '资料版本已变更，请重新同步。'}, status=status.HTTP_409_CONFLICT)

            payload = ProjectSourceUploadSerializer(data={'files': [request.FILES.get('file')]})
            payload.is_valid(raise_exception=True)
            file, = payload.validated_data['files']
            source_type, mime_type = UPLOAD_FORMATS[Path(file.name).suffix.lower()]
            if source_type == ProjectSource.Type.UPLOADED_MEDIA and request.data.get('selected') != '1':
                raise ValidationError({'file': '请选择要加入项目的音视频。'})
            source = source or ProjectSource(project=project, user=request.user, external_key=external_key, title=file.name[:240])
            previous_file = source.file.name
            if source.file and not previous_file.startswith(f'{WORKBENCH_SOURCE_PREFIX}{request.user.pk}/'):
                raise ValidationError({'file': '无效的关联资料。'})
            source.source_type = source_type
            source.mime_type = mime_type
            source.file_size = file.size
            source.file = file
            source.metadata = {'local_revision': revision}
            source.status = ProjectSource.Status.PENDING
            source.error_message = ''
            try:
                source.save()
            except Exception:
                if source.file._committed and source.file.name != previous_file:
                    source.file.delete(save=False)
                raise
            if previous_file and previous_file != source.file.name:
                transaction.on_commit(lambda: source.file.storage.delete(previous_file), robust=True)
            dispatch_project_source_processing(source)
        return Response(self.source_summary(self.sources(pk, with_alignment=True).get(pk=source.pk)))


class ProjectFileOperationView(ProjectSourceView):
    def post(self, request, pk, operation_id):
        self.require_personal_space()
        project = self.get_project(pk)
        key = file_request_key(operation_id)
        operation = cache.get(key)
        if (not operation or operation['user'] != request.user.pk or operation['project'] != pk
                or str(project.local_folder_id) != operation['folder'] or operation['expires_at'] <= time.time()
                or not AIUsageReservation.objects.filter(pk=operation['reservation'], user=request.user, status='pending').exists()):
            raise Http404
        action = request.data.get('action')
        write_key = operation.get('write_key')
        if action == 'claim':
            if not cache.add(f'{key}:claimed', True, timeout=20):
                return Response({'detail': '文件操作已领取。'}, status=status.HTTP_409_CONFLICT)
            if write_key and not cache.add(write_key, {
                'error': '上次写入结果未确认，请先检查项目文件夹。', 'unconfirmed': True,
            }, timeout=PROGRESS_TTL):
                cache.delete(f'{key}:claimed')
                return Response({'detail': '文件写入已领取。'}, status=status.HTTP_409_CONFLICT)
            return Response({'command': operation['command'], 'expires_at': operation['expires_at'], 'folder_id': operation['folder']})
        result = request.data.get('result')
        if (action != 'result' or not isinstance(result, dict) or len(json.dumps(result, ensure_ascii=False)) > 65000
                or not cache.get(f'{key}:claimed')):
            raise ValidationError({'result': '无效的桌面文件回执。'})
        if write_key and 'error' not in result:
            path = result.get('path')
            if result.get('saved') is not True or not isinstance(path, str) or not 0 < len(path) <= 2048:
                raise ValidationError({'result': '无效的文件保存回执。'})
            result = {'saved': True, 'path': path}
        if cache.add(f'{key}:received', True, timeout=20):
            if write_key:
                if 'error' in result:
                    cache.delete(write_key)
                else:
                    cache.set(write_key, {**result, 'digest': operation['digest']}, timeout=PROGRESS_TTL)
            cache.set(f'{key}:result', result, timeout=20)
        return Response(status=status.HTTP_204_NO_CONTENT)
