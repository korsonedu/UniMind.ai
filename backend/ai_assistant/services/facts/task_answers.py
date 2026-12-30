"""One submission contract for task creation, the answer card and formal grading."""
import base64
from collections import Counter
from contextlib import contextmanager
import hashlib
from io import BytesIO
import json
import math
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZipFile

from django.core.files.storage import default_storage
from rest_framework.exceptions import ValidationError

from courses.asr import ASRProviderRegistry, DummyASRProvider, VoskASRProvider
from core.file_validation import validate_upload_file
from .course_context import JPEG_PREFIX, _decode_visual_image
from .external_audio_asr import _oss_configured, _transcribe_with_oss
from .workbench_media import MEDIA_FORMATS
from .workbench_parsers import parse_docx_file, parse_pdf_document, parse_pptx_file


FORMATS = {
    'text': (1, (), 0, '文字说明或代码文本，不执行代码'),
    'image': (4, ('.jpg', '.jpeg'), 512, '图片，按顺序查看压缩后的画面'),
    'audio': (1, ('.wav', '.mp3', '.m4a', '.webm', '.ogg', '.mp4'), 8192, '口语录音，最多120秒，只评转写内容，不能判断发音、声调或音色'),
    'video': (1, ('.mp4', '.mov', '.webm'), 32768, '视频，最多120秒，仅评按时间抽取的画面，不评声音或连续动作细节'),
    'document': (1, ('.txt', '.md', '.pdf', '.docx', '.pptx'), 5120, '文件，仅读取可提取的正文，最多12000字，不评版式或扫描件'),
}
MAX_SECONDS = 120


def speech_provider():
    try:
        provider = ASRProviderRegistry.get_default_provider()
    except ValueError:
        return None
    if isinstance(provider, DummyASRProvider) or provider.supports_url and not _oss_configured():
        return None
    if isinstance(provider, VoskASRProvider):
        if not provider.config.get('model_path') or not Path(provider.config['model_path']).is_dir():
            return None
    elif not (provider.config.get('api_key') or '').strip():
        return None
    return provider


def capabilities():
    available = dict(FORMATS)
    if not (shutil.which('ffmpeg') and shutil.which('ffprobe')):
        available.pop('video')
        available.pop('audio')
    elif not speech_provider():
        available.pop('audio')
    return available


def submission_schema():
    return {'type': 'object', 'additionalProperties': False, 'minProperties': 1,
            'description': '列出本题必须提交的成果及数量，可组合。根据评价标准选择，不能用自述代替作品。未列出文字时仍可补充文字。',
            'properties': {kind: {'type': 'integer', 'minimum': 1, 'maximum': limit,
                'description': description + ('。文件格式 ' + ' '.join(ext) if kind not in ('text', 'image') else '')}
                for kind, (limit, ext, _, description) in capabilities().items()}}


def validate_requirements(required):
    available = capabilities()
    if not isinstance(required, dict) or not required or any(
            kind not in available or type(n) is not int or not 1 <= n <= available[kind][0]
            for kind, n in required.items()):
        raise ValidationError('请按当前工具支持的作答形式和数量重新设计任务。')
    return required


def answer_controls(definition):
    required = definition.get('submission', {})
    available = capabilities()
    return [{'kind': kind, 'required': required.get(kind, 0), 'limit': required.get(kind, limit),
             'extensions': extensions, 'max_bytes': kib * 1024, 'available': kind in available}
            for kind, (limit, extensions, kib, _) in FORMATS.items()
            if kind == 'text' or required.keys() <= {'text'} or kind in required]


def _document(raw, ext):
    if ext in ('.md', '.txt'):
        text = raw.decode('utf-8-sig')
    else:
        if ext == '.pdf':
            chunks, _ = parse_pdf_document(BytesIO(raw), preserve_page_anchors=True)
            if any(row.get('metadata', {}).get('needs_vision') for row in chunks):
                raise ValidationError('扫描页请改用带文字层的 PDF。')
        else:
            with ZipFile(BytesIO(raw)) as archive:
                if sum(item.file_size for item in archive.infolist()) > 32 * 1024 * 1024:
                    raise ValidationError('文档解压后过大。')
            chunks = (parse_docx_file if ext == '.docx' else parse_pptx_file)(BytesIO(raw))
        text = '\n'.join(row['content'] for row in chunks)
    if not text.strip() or '\x00' in text or len(text) > 12000:
        raise ValidationError('请提交含有可提取正文且不超过 12000 字的文档。')
    return text


def _media_input(path):
    fmt = 'ogg' if path.suffix == '.ogg' else MEDIA_FORMATS[path.suffix]
    return ['-protocol_whitelist', 'file,pipe', '-f', fmt, '-i', str(path)]


def _media_duration(path, kind):
    info = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', *_media_input(path),
        '-show_entries', 'format=duration:stream=codec_type,width,height', '-of', 'json'],
        stderr=subprocess.DEVNULL, timeout=8))
    streams = info['streams']
    if not any(s['codec_type'] == kind for s in streams) or any(
            s.get('width', 0) * s.get('height', 0) > 4096 * 2160 or
            kind == 'audio' and s['codec_type'] == 'video' for s in streams):
        raise ValidationError('请检查音视频轨道和分辨率。')
    duration = info['format'].get('duration')
    if not duration:
        # MediaRecorder WebM often has no container duration.
        progress = subprocess.check_output(['ffmpeg', '-nostdin', '-v', 'error', *_media_input(path),
            '-map', '0:' + kind[0] + ':0', '-t', '121', '-c', 'copy', '-progress', 'pipe:1', '-f', 'null', '-'],
            stderr=subprocess.DEVNULL, timeout=8).decode()
        duration = int(progress.rsplit('out_time_us=', 1)[1].splitlines()[0]) / 1_000_000
    duration = float(duration)
    if not math.isfinite(duration) or not 0 < duration <= MAX_SECONDS:
        raise ValidationError('音视频须为可播放的 120 秒以内片段。')
    return duration


def check_submission(definition, answer, uploads):
    required = definition.get('submission', {})
    controls = {c['kind']: c for c in answer_controls(definition)}
    counts = Counter({'text': int(bool(answer.strip()))})
    counts.update(kind for kind, _ in uploads)
    if not any(counts.values()):
        raise ValidationError('请先提交实际成果。')
    if any(counts[k] != n for k, n in required.items()):
        raise ValidationError('请按任务卡要求提交全部成果，核对类型和数量。')
    if uploads and (definition['response_type'] == 'objective' or any(
            k == 'text' or k not in controls or not controls[k]['available'] or counts[k] > controls[k]['limit']
            for k, _ in uploads)):
        raise ValidationError('任务不接受该类型或数量的附件，或相应评阅服务不可用。')
    manifest = []
    for kind, file in uploads:
        control = controls[kind]
        validate_upload_file(file, allowed_extensions=set(control['extensions']), max_size_bytes=control['max_bytes'])
        if not file.size:
            raise ValidationError('不能提交空文件。')
        ext = Path(file.name).suffix.lower()
        raw = file.read()
        file.seek(0)
        entry = {'kind': kind, 'name': file.name, 'sha256': hashlib.sha256(raw).hexdigest()}
        try:
            if kind == 'image':
                _decode_visual_image(JPEG_PREFIX + base64.b64encode(raw).decode())
            elif kind == 'document':
                _document(raw, ext)
            else:
                with TemporaryDirectory() as folder:
                    path = Path(folder) / ('answer' + ext)
                    path.write_bytes(raw)
                    entry['seconds'] = _media_duration(path, kind)
        except ValidationError:
            raise
        except Exception:
            raise ValidationError('无法读取提交文件，请检查文件格式和内容。') from None
        manifest.append(entry)
    return manifest


@contextmanager
def answer_storage(uploads):
    # Stage outside the row locks. Repeated submissions can return an existing receipt.
    from quizzes.models import ExamAnswerFiles
    staged = ExamAnswerFiles(files=[])
    try:
        for _, file in uploads:
            name = f'task_answers/{uuid4().hex}{Path(file.name).suffix.lower()}'
            staged.files.append(default_storage.save(name, file))
        yield staged
    except Exception:
        delete_files(staged.files)
        raise
    else:
        if not staged.result_id:
            delete_files(staged.files)


def delete_files(keys):
    for key in keys:
        if key.startswith('task_answers/'):
            default_storage.delete(key)


def _image(raw):
    return {'type': 'image_url', 'image_url': {'url': JPEG_PREFIX + base64.b64encode(raw).decode()}}


def _text(text):
    return {'type': 'text', 'text': text}


def _speech(path):
    provider = speech_provider()
    if not provider:
        raise ValueError('录音转写服务不可用。')
    wav = path.with_name('speech.wav')
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', *_media_input(path), '-t', str(MAX_SECONDS),
                    '-vn', '-ar', '16000', '-ac', '1', str(wav)], stderr=subprocess.DEVNULL, check=True, timeout=15)
    if provider.supports_url:
        provider.config = {**provider.config, 'max_wait': 45}
        result = _transcribe_with_oss(provider, str(wav))
    else:
        result = provider.transcribe(str(wav))
    if not result.full_text.strip():
        raise ValueError('未识别到语音，不能按空白答案评分。')
    return result.full_text


def grading_materials(result):
    required = result.question_snapshot.get('submission')
    parts = [_text('本题必交项及数量 ' + json.dumps(required))] if required else []
    for index, (entry, key) in enumerate(zip(result.answer_manifest, result.file_submission.files, strict=True), 1):
        with default_storage.open(key, 'rb') as file:
            raw = file.read()
        if hashlib.sha256(raw).hexdigest() != entry['sha256']:
            raise ValueError('附件与原始提交不一致。')
        kind = entry['kind']
        parts.append(_text(f'附件 {index}（{kind}）'))
        if kind == 'image':
            parts.append(_image(raw))
        elif kind == 'document':
            parts.append(_text(_document(raw, Path(key).suffix)))
        else:
            with TemporaryDirectory() as folder:
                path = Path(folder) / ('answer' + Path(key).suffix)
                path.write_bytes(raw)
                seconds = entry['seconds']
                if kind == 'audio':
                    parts.append(_text(f'录音时长 {seconds:.1f} 秒，自动转写如下。\n' + _speech(path)))
                    continue
                subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', *_media_input(path), '-an',
                    '-vf', f'fps={6/seconds},scale=960:960:force_original_aspect_ratio=decrease',
                    '-frames:v', '6', str(path.parent / '%d.jpg')], stderr=subprocess.DEVNULL, check=True, timeout=25)
                frames = sorted(path.parent.glob('*.jpg'))
                if not frames:
                    raise ValueError('无法读取视频画面。')
                parts.append(_text(f'视频时长 {seconds:.1f} 秒，以下为按时间顺序抽取的 {len(frames)} 帧，无声音。'))
                parts.extend(_image(frame.read_bytes()) for frame in frames)
    return parts
