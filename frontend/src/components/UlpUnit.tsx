import { useCallback, useEffect, useState, type ReactNode } from 'react';
import { ArrowLeft, TreeStructure, NotePencil } from '@phosphor-icons/react';
import api from '@/lib/api';
import { formatApiErrorToast } from '@/lib/apiError';
import { spaceStorageKey } from '@/lib/activeWorkspace';
import { Button } from './ui/button';
import { AnswerAssistance } from './AnswerAssistance';
import { Textarea } from './ui/textarea';

export type Material = {
  title: string; context: string; prompt: string;
  rows: { label: string; before: number; after: number }[];
};
type Draft = { report: string; answers: string[] };
type Review = {
  evidence: 'pass' | 'revise' | 'measure' | 'causality'; decision: 'pass' | 'revise' | 'pending';
  note: string; quote: string; earlier?: Review;
};
const helpLabels = { coach: '小宇带学', reference: '回看旧稿', example: '示范', hint: '提示' };
export type Work = Draft & {
  id: number; at: string; assisted: boolean | null;
  support: (keyof typeof helpLabels)[];
  checks: { label: string; correct: boolean; kind?: 'quote' }[];
};
type Attempt = Work & { shared: boolean; review: Review | null };
type Unit = {
  unit: string; title: string; index: number; revision: number; available: string[];
  material: Material; chunk: number | null; sources: { id: number; title: string }[]; report_first: boolean; sealed: string | null;
  draft: Draft | null; editing: boolean; support: string[]; help_text: string[]; attempts: Attempt[];
  next?: { module: string; responsibility: string; reason: string; cue: string };
  rubric?: string[]; reflection?: string;
};

export function SourceTable({ material }: { material: Material }) {
  return <div className="space-y-2">
    <p className="whitespace-pre-wrap break-words">{material.context}</p>
    {!!material.rows.length && <>
    <table className="w-full text-right tabular-nums">
      <thead><tr><th className="text-left">观察项</th><th>调整前</th><th>调整后</th></tr></thead>
      <tbody>{material.rows.map(row => <tr className="border-t" key={row.label}>
        <th className="py-2 text-left font-normal">{row.label}</th><td>{row.before}</td><td>{row.after}</td>
      </tr>)}</tbody>
    </table></>}
    {material.prompt && <p className="font-medium">{material.prompt}</p>}
  </div>;
}

export function SubmittedWork({ work, student = false }: { work: Work; student?: boolean }) {
  return <div className="space-y-2">
    {!student && <p className="text-xs text-muted-foreground">{new Date(work.at).toLocaleString()} · {work.assisted === null
      ? '帮助情况未知' : work.assisted ? '有帮助或反馈' : '自报独立完成'}
      {work.support.map(key => ' · ' + helpLabels[key])}</p>}
    <p className="whitespace-pre-wrap break-words">{work.report}</p>
    {work.checks.map((check, i) => <p key={check.label}>
      {check.kind === 'quote' ? '「' + work.answers[i] + '」' :
        <>{check.label} {work.answers[i]}% · {check.correct ? '计算正确' : '需核对'}</>}
    </p>)}
  </div>;
}

function Feedback({ attempt }: { attempt: Attempt }) {
  const review = attempt.review;
  if (!review) return null;
  return <div>
    <p className="font-medium">老师的反馈</p>
    {[review.earlier, review].map(item => item && <div key={item.decision}>
      {item.quote && <blockquote className="text-muted-foreground">「{item.quote}」</blockquote>}
      <p className="whitespace-pre-wrap">{item.note}</p>
    </div>)}
  </div>;
}

type Props = {
  projectId: number; userId: number; onBack: () => void;
  graph?: ReactNode; onCreateGraph?: () => void;
};

export function UlpUnit({ projectId, userId, onBack, graph, onCreateGraph }: Props) {
  const url = '/ai/projects/' + projectId + '/learning/ulp/';
  const position = spaceStorageKey('ulp-position:' + userId + ':' + projectId);
  const [unit, setUnit] = useState<Unit>();
  const [showGraph, setShowGraph] = useState(false);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState('');
  const [saved, setSaved] = useState(false);

  const loadUnit = useCallback((index?: number, chunk?: number | null, post?: object, signal?: AbortSignal) => {
    const pending = post ? api.post<Unit>(url, post)
      : api.get<Unit>(url, { params: { material: index, chunk }, signal });
    return pending.then(({ data }) => {
      if (signal?.aborted) return false;
      setUnit(data);
      sessionStorage.setItem(position, JSON.stringify([data.index, data.chunk]));
      return true;
    }).catch(err => {
      if (!signal?.aborted) setError(formatApiErrorToast(err, '学习单元暂时不可用，请重试。'));
      return false;
    }).finally(() => {
      if (!signal?.aborted) setBusy(false);
    });
  }, [url, position]);
  function request(index?: number, chunk?: number | null, post?: object) {
    setBusy(true); setError(''); setSaved(false);
    return loadUnit(index, chunk, post);
  }
  useEffect(() => {
    const controller = new AbortController();
    const resume = JSON.parse(sessionStorage.getItem(position) || 'null');
    const [index, chunk] = Array.isArray(resume) ? resume : [];
    void loadUnit(index, chunk, undefined, controller.signal);
    return () => controller.abort();
  }, [loadUnit, position]);

  useEffect(() => {
    if (busy || !unit?.attempts.some(a => a.shared && (!a.review || a.review.decision === 'pending'))) return;
    const controller = new AbortController();
    const refresh = async () => {
      if (document.hidden) return;
      try {
        const { data } = await api.get<Unit>(url, { params: { material: unit.index }, signal: controller.signal });
        if (!controller.signal.aborted && unit.revision === data.revision && data.unit === unit.unit) {
          setUnit(data);
        }
      } catch { /* Keep the current draft and retry on the next focus. */ }
    };
    const timer = window.setInterval(refresh, 15000);
    window.addEventListener('focus', refresh);
    return () => { controller.abort(); window.clearInterval(timer); window.removeEventListener('focus', refresh); };
  }, [unit, busy, url]);

  const cacheKey = unit && spaceStorageKey(['ulp', userId, projectId, unit.unit, unit.index, unit.revision].join(':'));
  return <section aria-label="学习单元" className="flex h-full min-h-0 min-w-0 flex-1 flex-col bg-background text-foreground">
    <header className="flex flex-wrap items-center justify-between gap-2 border-b px-4 py-3">
      <Button variant="ghost" size="sm" onClick={onBack}><ArrowLeft />返回项目</Button>
      <nav className="flex gap-1" aria-label="学习视图">
        <Button variant={showGraph ? 'ghost' : 'secondary'} size="sm" aria-pressed={!showGraph} onClick={() => setShowGraph(false)}>
          <NotePencil />学习任务</Button>
        {(graph || onCreateGraph) && <Button variant={showGraph ? 'secondary' : 'ghost'} size="sm" aria-pressed={showGraph}
          onClick={() => graph ? setShowGraph(true) : onCreateGraph?.()}><TreeStructure />知识图谱</Button>}
      </nav>
    </header>
    {showGraph && graph}
    <div hidden={showGraph} className="min-h-0 flex-1 overflow-y-auto">
      <fieldset disabled={busy} className="mx-auto min-w-0 max-w-3xl space-y-5 px-5 py-7 text-[15px] leading-7 sm:px-9">
        {unit && cacheKey && <>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h2 className="text-xl font-semibold tracking-tight">{unit.title}</h2>
            {!!unit.sources?.length && <select aria-label="选择学习材料" className="max-w-full rounded-lg border bg-background p-2 text-sm"
              value={unit.chunk || ''} onChange={e => void request(0, Number(e.target.value) || null)}>
              <option value="">示例数据</option>
              {unit.sources.map(s => <option key={s.id} value={s.id}>{s.title}</option>)}
            </select>}
          </div>
          <Activity key={cacheKey} unit={unit} cacheKey={cacheKey} load={i => void request(i)} onEdit={() => setSaved(false)}
            send={async data => {
              if (await request(unit.index, unit.chunk, { ...data, unit: unit.unit, chunk: unit.chunk, material: unit.index, revision: unit.revision })) {
                sessionStorage.removeItem(cacheKey);
                setSaved(data.action === 'draft');
                if (data.reference !== undefined) await request(data.reference);
              }
            }} />
        </>}
        {busy && !unit && <p role="status">正在读取学习记录…</p>}
        {saved && <p role="status">草稿已保存到项目</p>}
        {error && <div role="alert">{error} <Button size="sm" variant="outline" onClick={() => void request()}>重新载入</Button></div>}
      </fieldset>
    </div>
  </section>;
}

function Activity({ unit, cacheKey, load, send, onEdit }: {
  unit: Unit; cacheKey: string; load: (index: number) => void; onEdit: () => void;
  send: (data: Draft & { action: string; self_reported?: string; support?: string; reference?: number }) => void;
}) {
  const { attempts, next, material, report_first: first } = unit;
  const last = attempts.at(-1);
  const [assistance, setAssistance] = useState('unknown');
  const [editing, setEditing] = useState(unit.editing || !!sessionStorage.getItem(cacheKey));
  const [draft, setDraft] = useState<Draft>(() => JSON.parse(sessionStorage.getItem(cacheKey) || 'null')
    ?? unit.draft ?? { report: '', answers: [] });
  const hasNext = unit.index + 1 < unit.available.length;
  const assisted = !!unit.support.length || !!last;
  function edit(change: Partial<Draft>) {
    const value = { ...draft, ...change };
    sessionStorage.setItem(cacheKey, JSON.stringify(value));
    setDraft(value);
    onEdit();
  }

  return <>
    {!unit.chunk && <div className="flex flex-wrap items-center gap-2">{unit.available.map((name, i) => {
      const reference = i < unit.index && !assisted;
      return i === unit.index ? <strong key={name}>{name}</strong> : <Button key={name} size="sm" variant="outline"
        onClick={() => reference ? send({ ...draft, action: 'help', support: 'reference', reference: i }) : load(i)}>
        {reference ? '回看' + name + '（转为练习）' : name}
      </Button>;
    })}<span className="text-xs text-muted-foreground">虚构数据 · 不计入成绩</span></div>}
    <SourceTable material={material} />
    {last && next && <section className="space-y-3 rounded-xl bg-muted/50 p-4">
      <h3 className="font-semibold">第 {attempts.length} 版</h3>
      {!editing && <SubmittedWork work={last} student />}
      <Feedback attempt={last} />
      <p>{next.reason} {next.cue}</p>
      <p className="font-medium">下一步 · {next.responsibility}</p>
      <details><summary className="cursor-pointer">检查自己的判断</summary>{unit.rubric?.map(text => <p key={text}>{text}</p>)}<p>{unit.reflection}</p></details>
      {!editing && <div className="flex flex-wrap gap-2">
        <Button variant={next.module === 'transfer' && hasNext ? 'outline' : 'default'} onClick={() => setEditing(true)}>修订这一版</Button>
        {hasNext && <Button variant={next.module === 'transfer' ? 'default' : 'outline'} onClick={() => load(unit.index + 1)}>换材料检验</Button>}
      </div>}
    </section>}
    {editing && <>
      {unit.help_text.map(text => <p key={text} className="rounded-lg bg-muted/60 p-3">{text}</p>)}
      {!first && (unit.chunk ? <label className="block space-y-2"><span className="font-medium">引用原文</span>
        <Textarea rows={2} maxLength={600} value={draft.answers[0] || ''} onChange={e => edit({ answers: [e.target.value] })} />
      </label> : <div className="space-y-2">
        <h3 className="font-medium">变化率（下降用负数）</h3>
        <div className="grid gap-3 sm:grid-cols-2">{material.rows.map((row, i) => <label key={row.label} className="flex items-center gap-2">
          <span className="flex-1">{row.label}</span>
          <input className="um-focus-field w-20 rounded-md border bg-background px-2 py-1 text-right"
            aria-label={row.label + '变化率'} maxLength={20} value={draft.answers[i] || ''}
            onChange={e => edit({ answers: material.rows.map((_, j) => j === i ? e.target.value : draft.answers[j] || '') })} /> %
        </label>)}</div>
      </div>)}
      <label className="block space-y-2"><span className="font-medium">{unit.sealed ? '已保留的初稿' : unit.chunk ? '我的判断与理由' : '给负责人的说明'}</span>
        <Textarea rows={5} maxLength={6000} value={draft.report} readOnly={!!unit.sealed}
          onChange={e => edit({ report: e.target.value })} />
      </label>
      {!first && !assisted && <AnswerAssistance value={assistance} onChange={setAssistance} />}
      {first && <p>先提交原稿，再补充计算。原稿将保留，完成后可另存修订版。</p>}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap gap-2">
          {['hint', 'example'].map((key, i) => !unit.support.includes(key) &&
            <Button size="sm" variant="outline" key={key} onClick={() => send({ ...draft, action: 'help', support: key })}>
              {i ? '看示范' : '看提示'}</Button>)}
        </div>
        <div className="flex gap-2">
          <Button variant="ghost" onClick={() => send({ ...draft, action: 'draft' })}>保存草稿</Button>
          <Button disabled={!draft.report.trim() || (unit.chunk ? !draft.answers[0]?.trim() : !first && material.rows.some((_, i) => !draft.answers[i]?.trim()))}
            onClick={() => send({ ...draft, action: first ? 'seal' : 'submit',
              self_reported: ['hint', 'guided'].includes(assistance) ? 'assisted' : assistance })}>
            {first ? '提交初稿' : '提交作答'}</Button>
        </div>
      </div>
      {unit.index > 0 && <p className="text-xs text-muted-foreground">{assisted ? '本次为受助练习' : '查看帮助后转为受助练习'}</p>}
    </>}
    {!!attempts.length && <details className="space-y-3 border-t pt-3">
      <summary className="cursor-pointer">历次提交（{attempts.length}）</summary>
      {attempts.map((attempt, i) => <details key={attempt.id}><summary className="cursor-pointer">第 {i + 1} 版 · {new Date(attempt.at).toLocaleString()}</summary>
        <SubmittedWork work={attempt} student /><Feedback attempt={attempt} />
      </details>)}
    </details>}
  </>;
}
