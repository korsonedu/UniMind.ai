import { useContext, useEffect, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { WorkspaceActiveContext } from './WorkspaceContext';
import { t } from '@/i18n';
import api from '@/lib/api';
import { useAuthStore } from '@/store/useAuthStore';

type Kind = 'image' | 'audio' | 'video' | 'document';
export type AnswerControl = {
  kind: Kind | 'text'; required: number; limit: number; available: boolean; extensions: string[]; max_bytes: number;
};
export type AnswerFile = { kind: Kind; file: File };

const labels = { image: '图片', audio: '录音', video: '视频', document: '文档', text: '文字说明' };
const hints = {
  image: '按顺序添加，图片会压缩后评阅。',
  audio: '最长 2 分钟，按转写内容评阅，无法判断发音和语调。',
  video: '最长 2 分钟，仅评阅抽取的画面，不评声音和连续动作。',
  document: '仅评阅可提取的正文，最多 12000 字。',
};

export function answerReady(controls: AnswerControl[], text: string, files: AnswerFile[]) {
  return (!!text.trim() || files.length > 0) && controls.every(c => !c.required || (c.available &&
    (c.kind === 'text' ? !!text.trim() : files.filter(f => f.kind === c.kind).length === c.required)));
}

async function compressImage(file: File, limit: number) {
  const image = new Image();
  image.src = URL.createObjectURL(file);
  try {
    await image.decode();
    const scale = Math.min(1, 1280 / Math.max(image.naturalWidth, image.naturalHeight));
    const canvas = document.createElement('canvas');
    canvas.width = Math.max(1, Math.round(image.naturalWidth * scale));
    canvas.height = Math.max(1, Math.round(image.naturalHeight * scale));
    const context = canvas.getContext('2d');
    if (!context) throw new Error();
    context.fillStyle = '#fff';
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.drawImage(image, 0, 0, canvas.width, canvas.height);
    for (const quality of [.9, .8, .65, .5]) {
      const blob = await new Promise<Blob | null>(resolve => canvas.toBlob(resolve, 'image/jpeg', quality));
      if (blob && blob.size <= limit) return new File([blob], 'photo.jpg', { type: blob.type });
    }
    throw new Error();
  } finally { URL.revokeObjectURL(image.src); }
}

function Preview({ file, kind }: AnswerFile) {
  const [url, setUrl] = useState('');
  useEffect(() => {
    const src = URL.createObjectURL(file);
    setUrl(src);
    return () => URL.revokeObjectURL(src);
  }, [file]);
  if (!url) return null;
  if (kind === 'image') return <img className="max-h-72 rounded-lg object-contain" alt={t('作答图片')} src={url} />;
  if (kind === 'video') return <video className="max-h-72 w-full" controls playsInline src={url} />;
  if (kind === 'audio') return <audio className="w-full" controls src={url} />;
  return <a className="break-all underline" href={url} download={file.name}>{file.name}</a>;
}

function Recording({ disabled, onFile, setBusy, onError }: {
  disabled: boolean; onFile: (file: File) => void; setBusy: (busy: boolean) => void; onError: (error: string) => void;
}) {
  const recorder = useRef<MediaRecorder | null>(null);
  const [recording, setRecording] = useState(false);
  const active = useContext(WorkspaceActiveContext);
  const mounted = useRef(false);
  const visible = useRef(active);
  useEffect(() => {
    visible.current = active;
    if (!active && recorder.current?.state === 'recording') recorder.current.stop();
  }, [active]);
  useEffect(() => {
    mounted.current = true;
    const stop = () => { if (recorder.current?.state === 'recording') recorder.current.stop(); };
    const onHide = () => { if (document.hidden) stop(); };
    document.addEventListener('visibilitychange', onHide);
    return () => {
      mounted.current = false;
      document.removeEventListener('visibilitychange', onHide);
      stop();
      recorder.current?.stream.getTracks().forEach(track => track.stop());
    };
  }, []);
  if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') return null;

  async function start() {
    setBusy(true);
    onError('');
    let stream: MediaStream | undefined;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (!mounted.current || !visible.current || document.hidden) throw new Error();
      const rec = new MediaRecorder(stream);
      recorder.current = rec;
      const chunks: Blob[] = [];
      let failed = false;
      rec.onerror = () => { failed = true; };
      rec.ondataavailable = event => { if (event.data.size) chunks.push(event.data); };
      rec.onstop = () => {
        clearTimeout(timer);
        rec.stream.getTracks().forEach(track => track.stop());
        if (!mounted.current) return;
        setRecording(false);
        setBusy(false);
        const ext = rec.mimeType.includes('mp4') ? 'm4a' : rec.mimeType.includes('ogg') ? 'ogg' : 'webm';
        if (!failed && chunks.length) onFile(new File(chunks, 'recording.' + ext, { type: rec.mimeType }));
        else onError(t('未收到录音，请重新录制。'));
      };
      rec.start();
      const timer = window.setTimeout(() => { if (rec.state === 'recording') rec.stop(); }, 119000);
      setRecording(true);
    } catch {
      stream?.getTracks().forEach(track => track.stop());
      if (mounted.current) {
        setBusy(false);
        onError(t('无法录音，请检查麦克风权限或选择音频文件。'));
      }
    }
  }

  return <button type="button" className="um-inline-practice-picker" disabled={!recording && disabled}
    onClick={() => recording ? recorder.current?.stop() : void start()}>
    {recording ? t('停止录音') : t('开始录音')}
  </button>;
}

export function TaskAnswerFiles({ controls, files, setFiles, locked, setBusy, onError }: {
  controls: AnswerControl[]; files: AnswerFile[]; setFiles: (files: AnswerFile[]) => void;
  locked: boolean; setBusy: (busy: boolean) => void; onError: (error: string) => void;
}) {
  const textOnly = controls.some(c => c.kind === 'text' && c.required) && !controls.some(c => c.kind !== 'text' && c.required);
  const fields = controls.map(control => {
    const { kind, required, limit, extensions, available, max_bytes } = control;
    if (kind === 'text') return required && (!textOnly || files.length > 0) ? <p key={kind}>{t('需填写文字说明')}</p> : null;
    if (!available) return required ? <p key={kind} role="alert">{t('{0}评阅暂不可用，请联系小宇调整任务。', { 0: t(labels[kind]) })}</p> : null;
    const selected = files.filter(f => f.kind === kind);
    const add = async (list: File[]) => {
      if (!list.length) return;
      onError('');
      if (selected.length + list.length > limit) {
        onError(t('还可添加 {0} 个文件。', { 0: limit - selected.length }));
        return;
      }
      setBusy(true);
      try {
        const next = [...files];
        for (const input of list) {
          const file = kind === 'image' ? await compressImage(input, max_bytes) : input;
          if (!file.size || file.size > max_bytes) throw new Error();
          next.push({ kind, file });
        }
        setFiles(next);
      } catch { onError(t('文件无法读取或过大，请检查后重试。')); }
      finally { setBusy(false); }
    };
    return <div key={kind}>
      <div className="flex flex-wrap items-center gap-2">
        {selected.length < limit && <>
          {kind === 'audio' && <Recording disabled={locked} onFile={file => void add([file])} setBusy={setBusy} onError={onError} />}
          <label className="um-inline-practice-picker">
            {t('添加{0}', { 0: t(labels[kind]) })}
            <input type="file" accept={kind === 'image' ? 'image/*' : extensions.join(',')} multiple={limit > 1}
              disabled={locked} onChange={event => {
                void add(Array.from(event.target.files || []));
                event.target.value = '';
              }} />
          </label>
        </>}
        <span className="um-inline-practice-caption">{t(labels[kind])} · {required ? t('必交') : t('可选')} {selected.length}/{limit}</span>
      </div>
      {(!!required || !!selected.length) && <p className="um-inline-practice-caption">{t(hints[kind])}
        {kind !== 'image' && ' ' + max_bytes / 1048576 + ' MB · ' + extensions.join(' ')}</p>}
      {selected.map((entry, index) => <div key={index}>
        <div className="flex items-center justify-between">
          <span>{t(labels[kind])} {index + 1}</span>
          <button className="min-h-10 text-sm text-destructive" type="button" disabled={locked}
            aria-label={t('移除{0} {1}', { 0: t(labels[kind]), 1: index + 1 })}
            onClick={() => setFiles(files.filter(f => f !== entry))}>{t('移除')}</button>
        </div>
        <Preview {...entry} />
      </div>)}
    </div>;
  });
  return <div className="my-3 space-y-2">
    {textOnly ? <details className="um-inline-practice-notes">
      <summary>{t('补充作答材料')}</summary>{fields}
    </details> : fields}
    {!!files.length && <p className="um-inline-practice-caption">{t('提交后由 AI 评阅，附件不存入本地草稿。')}</p>}
  </div>;
}

function SubmittedFile({ examId, index, kind }: { examId: number; index: number; kind: Kind }) {
  const userId = useAuthStore(state => state.user?.id);
  const { data, isFetching, refetch, isError } = useQuery({
    queryKey: ['exams', 'answer-file', userId, examId, index],
    enabled: kind === 'image',
    queryFn: async ({ signal }) => {
      const response = await api.get<Blob>(`/quizzes/exams/${examId}/answer-files/${index}/`, { signal, responseType: 'blob' });
      return new File([response.data], response.headers['x-answer-name'] ? decodeURIComponent(response.headers['x-answer-name']) : t(labels[kind]),
        { type: response.data.type });
    },
    gcTime: 0,
  });
  if (data) return <Preview file={data} kind={kind} />;
  return <button type="button" disabled={isFetching} className="min-h-10 underline" onClick={() => void refetch()}>
    {isError ? t('重试') : t('查看{0}', { 0: t(labels[kind]) })} {index + 1}</button>;
}

export function SubmittedFiles({ examId, kinds }: { examId: number; kinds: Kind[] }) {
  return <div className="my-2 space-y-2">{kinds.map((kind, index) =>
    <SubmittedFile key={index} examId={examId} index={index} kind={kind} />)}</div>;
}
