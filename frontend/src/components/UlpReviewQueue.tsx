import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import api from '@/lib/api';
import { formatApiErrorToast } from '@/lib/apiError';
import { Button } from './ui/button';
import { Textarea } from './ui/textarea';
import { SourceTable, SubmittedWork, type Material, type Work } from './UlpUnit';

const verdict = { pass: '通过', revise: '需修订', measure: '需区分统计口径', causality: '因果依据不足', pending: '待评审' };
const url = '/ai/ulp/reviews/';
type Queue = { next: number | null; rubric: string[]; items: (Work & {
  student: string; material: Material; earlier: { evidence: keyof typeof verdict; note: string; quote: string } | null;
})[] };

export function UlpReviewQueue({ workspaceId }: { workspaceId: number }) {
  const [queue, setQueue] = useState('new');
  const [after, setAfter] = useState(0);
  const { data, error, refetch, isFetching } = useQuery({
    queryKey: ['ulp-reviews', workspaceId, queue, after], gcTime: 0, retry: false,
    queryFn: async ({ signal }) => (await api.get<Queue>(url, { signal, params: { queue, after } })).data,
  });
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  async function review(attempt: number, form: HTMLFormElement) {
    setBusy(true); setNotice('');
    try {
      await api.post(url, { attempt, ...Object.fromEntries(new FormData(form)) });
      setNotice('评审已返回原稿。');
      await refetch();
    } catch (err) {
      setNotice(formatApiErrorToast(err, '提交失败，请刷新后核对该版本。'));
    } finally { setBusy(false); }
  }

  return <div className="space-y-3 p-4 text-sm leading-6">
    {['new', 'later'].map(key => <Button key={key} size="sm" disabled={busy} variant={queue === key ? 'default' : 'outline'}
      onClick={() => { setQueue(key); setAfter(0); setNotice(''); }}>{key === 'new' ? '新提交' : '待补评'}</Button>)}
    {!!after && <Button size="sm" disabled={busy} onClick={() => setAfter(0)}>首页</Button>}
    {data?.next && <Button size="sm" disabled={busy} onClick={() => setAfter(data.next!)}>下一页</Button>}
    <Button size="sm" variant="outline" disabled={busy || isFetching} onClick={() => void refetch()}>刷新待评作品</Button>
    {notice && <p role="status">{notice}</p>}
    {error ? <p role="alert">{formatApiErrorToast(error, '无法读取作品。')}</p> :
      !data ? <p>正在读取…</p> : !data.items.length ? <p>暂无待评作品。</p> :
      data.items.map(item => <details key={item.id} className="rounded-xl border p-4">
        <summary className="cursor-pointer font-medium">{item.student} · {item.material.title} · {new Date(item.at).toLocaleString()}</summary>
        <div className="mt-4 grid gap-5 md:grid-cols-2">
          <SourceTable material={item.material} />
          <div className="min-w-0 space-y-3">
            <SubmittedWork work={item} />
            {item.earlier && <p>上次批注 {item.earlier.quote} {item.earlier.note}</p>}
            <form key={item.earlier ? 'continue' : 'start'} onSubmit={e => { e.preventDefault(); void review(item.id, e.currentTarget); }}>
              <fieldset className="min-w-0 space-y-3" disabled={busy}>
                {['evidence', 'decision'].map((name, i) => <label key={name} className="block">
                  {data.rubric[i]}
                  {i === 0 && item.earlier ? <strong>{verdict[item.earlier.evidence]}
                    <input type="hidden" name={name} value={item.earlier.evidence} /></strong> :
                    <select required name={name} defaultValue="" className="block rounded-md border bg-background p-1">
                      <option value="" disabled>请选择</option><option value="pass">通过</option><option value="revise">需修订</option>
                      {i === 0 && <><option value="measure">需区分统计口径</option><option value="causality">因果依据不足</option></>}
                      {i === 1 && !item.earlier && <option value="pending">稍后评审</option>}
                    </select>}
                </label>)}
                <label className="block">引用原句（选填）<Textarea name="quote" maxLength={600} /></label>
                <label className="block">给学生的批注<Textarea required name="note" maxLength={1200} placeholder="说明依据和下一步建议" /></label>
                <Button size="sm" type="submit">提交本版评审</Button>
              </fieldset>
            </form>
          </div>
        </div>
      </details>)}
  </div>;
}
