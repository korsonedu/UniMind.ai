import { useEffect, useMemo, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Check, Code, Copy } from '@phosphor-icons/react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { MorphButton } from '@/components/ui/morph-button';
import { SelectField, SelectOption } from '@/components/ui/select';
import { Switch } from '@/components/ui/switch';
import { ExternalMcpServers } from '@/components/ExternalMcpServers';
import { getLocale, t } from '@/i18n';
import api from '@/lib/api';
import { activeWorkspace } from '@/lib/activeWorkspace';
import { prefersReducedMotion } from '@/lib/motion';
import { getServerOrigin } from '@/lib/serverConfig';

type Connection = {
  id: number;
  name: string;
  can_write: boolean;
  share_notes: boolean;
  project_name: string | null;
  expires_at: string | null;
  last_used_at: string | null;
};
type CopyField = 'token' | 'endpoint' | 'snippet';

function splitSecretToken(token: string): { prefix: string; middle: string[]; suffix: string } {
  if (token.length <= 8) {
    const prefixLen = Math.min(2, token.length);
    const suffixLen = Math.max(0, Math.min(2, token.length - prefixLen));
    const mid = token.slice(prefixLen, token.length - suffixLen);
    return {
      prefix: token.slice(0, prefixLen),
      middle: Array.from(mid),
      suffix: suffixLen ? token.slice(token.length - suffixLen) : '',
    };
  }
  const prefixMatch = token.match(/^[a-zA-Z0-9]+_[a-zA-Z0-9]*_?/);
  const candidatePrefixLen = prefixMatch && prefixMatch[0].length <= 10 ? prefixMatch[0].length : 6;
  const suffixLen = 4;
  const prefixLen = Math.min(candidatePrefixLen, Math.max(0, token.length - suffixLen - 1));
  return {
    prefix: token.slice(0, prefixLen),
    middle: Array.from(token.slice(prefixLen, token.length - suffixLen)),
    suffix: token.slice(token.length - suffixLen),
  };
}

async function copyText(value: string, container: HTMLElement): Promise<boolean> {
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(value);
      return true;
    } catch {
      // Fallback below for restricted clipboard contexts.
    }
  }
  const textarea = document.createElement('textarea');
  textarea.value = value;
  textarea.setAttribute('readonly', '');
  textarea.style.position = 'fixed';
  textarea.style.opacity = '0';
  const previousFocus = document.activeElement;
  container.appendChild(textarea);
  try {
    textarea.select();
    return document.execCommand('copy');
  } catch {
    return false;
  } finally {
    textarea.remove();
    if (previousFocus instanceof HTMLElement) previousFocus.focus();
  }
}

export function LearningMemoryConnections() {
  const [busy, setBusy] = useState<'create' | 'revoke' | null>(null);
  const [name, setName] = useState('');
  const [canWrite, setCanWrite] = useState(false);
  const [shareNotes, setShareNotes] = useState(false);
  const [expiresInDays, setExpiresInDays] = useState('90');
  const [issuedToken, setIssuedToken] = useState<string | null>(null);
  const [issuedName, setIssuedName] = useState('');
  const [copiedField, setCopiedField] = useState<CopyField | null>(null);
  const [sweepingField, setSweepingField] = useState<CopyField | null>(null);
  const [sweepNonce, setSweepNonce] = useState(0);
  const [dismissPhase, setDismissPhase] = useState<'idle' | 'masking' | 'collapsing'>('idle');
  const [error, setError] = useState(false);
  const [createFailed, setCreateFailed] = useState(false);

  const connectionNameRef = useRef<HTMLInputElement>(null);
  const credentialDialogRef = useRef<HTMLDivElement>(null);
  const timersRef = useRef<number[]>([]);

  const url = '/ai/learning-memory/grants/';
  const connections = useQuery({
    queryKey: ['learning-memory-connections', activeWorkspace()],
    queryFn: ({ signal }) => api.get<Connection[]>(url, { signal }).then(response => response.data),
  });
  const server = getServerOrigin() || window.location.origin;
  const endpoint = new URL('/api/ai/learning-memory/mcp/', server).href;
  const stdioProxyCommand = `npx -y @unimind/mcp-proxy --url ${endpoint}`;
  const isMasking = dismissPhase !== 'idle';
  const isCollapsing = dismissPhase === 'collapsing';

  function scheduleTimer(fn: () => void, delayMs: number) {
    const id = window.setTimeout(() => {
      timersRef.current = timersRef.current.filter(item => item !== id);
      fn();
    }, delayMs);
    timersRef.current.push(id);
  }

  function clearAllTimers() {
    for (const id of timersRef.current) {
      window.clearTimeout(id);
    }
    timersRef.current = [];
  }

  useEffect(() => clearAllTimers, []);

  const tokenParts = useMemo(
    () => (issuedToken ? splitSecretToken(issuedToken) : null),
    [issuedToken],
  );

  const mcpConfigSnippet = useMemo(() => {
    if (!issuedToken) return '';
    return JSON.stringify(
      {
        mcpServers: {
          unimind: {
            url: endpoint,
            headers: {
              Authorization: `Bearer ${issuedToken}`,
            },
          },
        },
      },
      null,
      2,
    );
  }, [endpoint, issuedToken]);

  const snippetLines = useMemo(
    () => (mcpConfigSnippet ? mcpConfigSnippet.split('\n') : []),
    [mcpConfigSnippet],
  );

  async function handleCopy(field: CopyField, value: string) {
    const ok = await copyText(value, credentialDialogRef.current ?? document.body);
    if (ok) {
      setCopiedField(field);
      setSweepingField(field);
      setSweepNonce(n => n + 1);
      toast.success(
        field === 'token'
          ? t('已复制 Bearer 凭证')
          : field === 'endpoint'
            ? t('已复制 MCP 地址')
            : t('已复制 Claude / Codex 配置 JSON'),
      );
      scheduleTimer(() => {
        setSweepingField(current => (current === field ? null : current));
      }, 720);
      scheduleTimer(() => {
        setCopiedField(current => (current === field ? null : current));
      }, 2000);
    } else {
      toast.error(t('复制失败，请手动选中复制。'));
    }
  }

  function handleConfirmSaved() {
    if (!issuedToken || isMasking) return;
    clearAllTimers();

    function finish() {
      setIssuedToken(null);
      setCopiedField(null);
      setSweepingField(null);
    }

    if (prefersReducedMotion()) {
      finish();
      return;
    }
    setDismissPhase('masking');
    scheduleTimer(() => {
      credentialDialogRef.current?.focus({ preventScroll: true });
      setDismissPhase('collapsing');
      scheduleTimer(finish, 430);
    }, 260);
  }

  async function create() {
    setBusy('create');
    setCreateFailed(false);
    setError(false);
    const createdName = name.trim();
    try {
      const response = await api.post<{ token: string }>(url, {
        name: createdName, can_write: canWrite, share_notes: shareNotes,
        expires_in_days: expiresInDays === 'never' ? null : Number(expiresInDays),
      });
      clearAllTimers();
      setIssuedName(createdName);
      setIssuedToken(response.data.token);
      setDismissPhase('idle');
      setCopiedField(null);
      setSweepingField(null);
      setName('');
      setCanWrite(false);
      setShareNotes(false);
      setExpiresInDays('90');
      void connections.refetch();
    } catch {
      setError(true);
      setCreateFailed(true);
    } finally {
      setBusy(null);
    }
  }

  async function revoke(id: number) {
    setBusy('revoke');
    setError(false);
    try {
      await api.delete(`${url}${id}/`);
      void connections.refetch();
    } catch {
      setError(true);
    } finally {
      setBusy(null);
    }
  }

  return <>
    <h3 className="um-settings-group-title um-mcp-first-title">{t('向外部 Agent 开放学习记忆（MCP Server）')}</h3>
    <section className="um-settings-group">
      <form onSubmit={event => { event.preventDefault(); if (!busy && name.trim()) void create(); }}>
        <div className="um-settings-row">
          <div><label htmlFor="learning-memory-endpoint">{t('MCP 地址')}</label></div>
          <Input id="learning-memory-endpoint" readOnly value={endpoint} onFocus={event => event.currentTarget.select()} />
        </div>
        <div className="um-settings-row">
          <div>
            <label htmlFor="learning-memory-stdio-proxy">{t('本地 stdio 代理命令')}</label>
            <p>{t('供 Claude Desktop、Raycast、Obsidian 等仅支持 stdio 的桌面客户端使用')}</p>
          </div>
          <Input id="learning-memory-stdio-proxy" readOnly value={stdioProxyCommand} onFocus={event => event.currentTarget.select()} />
        </div>
        <div className="um-settings-row">
          <div><label htmlFor="learning-memory-connection-name">{t('连接名称')}</label></div>
          <Input ref={connectionNameRef} id="learning-memory-connection-name" required maxLength={80} placeholder="Codex / Claude / Cursor / WorkBuddy" value={name}
            onChange={event => { setName(event.target.value); setCreateFailed(false); }} />
        </div>
        <div className="um-settings-row">
          <div><label htmlFor="learning-memory-expiry">{t('凭证有效期')}</label></div>
          <SelectField id="learning-memory-expiry" value={expiresInDays} onValueChange={setExpiresInDays}>
            <SelectOption value="30">{t('30 天')}</SelectOption>
            <SelectOption value="90">{t('90 天（推荐）')}</SelectOption>
            <SelectOption value="365">{t('1 年')}</SelectOption>
            <SelectOption value="never">{t('长期有效')}</SelectOption>
          </SelectField>
        </div>
        <div className="um-settings-row">
          <div><label htmlFor="learning-memory-notes">{t('共享学习笔记')}</label></div>
          <Switch id="learning-memory-notes" checked={shareNotes} onCheckedChange={setShareNotes} />
        </div>
        <div className="um-settings-row">
          <div><label htmlFor="learning-memory-write">{t('允许外部 Agent 写入学习记录')}</label></div>
          <Switch id="learning-memory-write" checked={canWrite} onCheckedChange={setCanWrite} />
        </div>
        <div className="um-settings-row um-mcp-submit-row">
          <MorphButton type="submit" disabled={!!busy || !name.trim()}
            status={busy === 'create' ? 'loading' : createFailed ? 'error' : issuedToken && !name.trim() ? 'success' : 'idle'}
            idleLabel={t('创建连接凭证')} loadingLabel={t('正在创建…')}
            successLabel={t('连接凭证已创建')} errorLabel={t('重试创建')} />
        </div>
      </form>
    </section>
    {(error || connections.isError) && <p className="um-desktop-error um-mcp-error" role="alert">{t('连接操作未完成，请重试。')}</p>}
    <Dialog open={!!issuedToken} onOpenChange={open => { if (!open) handleConfirmSaved(); }}>
      <DialogContent
        ref={credentialDialogRef}
        className="um-settings-edit-dialog gap-0 transition-[max-width] duration-300 ease-out sm:data-[compact=true]:max-w-xs"
        data-compact={isCollapsing}
        showClose={false}
        onInteractOutside={event => event.preventDefault()}
        onCloseAutoFocus={event => {
          event.preventDefault();
          connectionNameRef.current?.focus();
        }}
      >
        <DialogHeader className="min-w-0">
          <DialogTitle className="text-lg break-words">
            {t('连接凭证已创建')} · {issuedName}
          </DialogTitle>
        </DialogHeader>
        {issuedToken && tokenParts && <div className="um-grid-collapse min-w-0" data-open={!isCollapsing} inert={isCollapsing}>
          <div className="min-w-0">
            <div className="space-y-3.5 pt-4">
              <DialogDescription className="text-center sm:text-left">
                {t('此 Bearer 凭证仅显示这一次，关闭后将无法再次查看，请先复制并妥善保存。')}
              </DialogDescription>
              {/* Bearer Token with staggered character-by-character masking + selection sweep */}
              <div className="space-y-1.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-medium text-[hsl(var(--foreground))]">{t('Bearer 凭证')}</span>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={isMasking}
                    aria-label={t(copiedField === 'token' ? '已复制 Bearer 凭证' : '复制 Bearer 凭证')}
                    data-copied={copiedField === 'token' ? 'true' : 'false'}
                    className="h-7 px-2.5 text-xs bg-[hsl(var(--card))] border-[hsl(var(--border))] data-[copied=true]:border-[hsl(var(--unimind-blue)/0.45)] data-[copied=true]:text-[hsl(var(--unimind-blue))]"
                    onClick={() => void handleCopy('token', issuedToken)}
                  >
                    <span key={copiedField === 'token' ? 'copied' : 'copy'} className="um-morph-label">
                      {copiedField === 'token'
                        ? <Check size={13} weight="bold" aria-hidden="true" />
                        : <Copy size={13} aria-hidden="true" />}
                      <span>{copiedField === 'token' ? t('已复制') : t('复制')}</span>
                    </span>
                  </Button>
                </div>
                <div
                  className="rounded-lg border border-[hsl(var(--border))] bg-[hsl(var(--card))] px-3 py-2 font-mono text-xs text-[hsl(var(--foreground))] overflow-x-auto"
                  aria-label={`${t('Bearer 凭证')} ${issuedName}`}
                >
                  <span className="um-code-line-wrap whitespace-nowrap">
                    <span
                      key={`token-hl-${sweepNonce}`}
                      className="um-code-line-hl"
                      data-sweeping={sweepingField === 'token' ? 'true' : 'false'}
                      aria-hidden="true"
                    />
                    <span className="relative z-[1] select-all">
                      <span>{tokenParts.prefix}</span>
                      <span
                        className="um-secret-dots"
                        data-visible={isMasking ? 'true' : 'false'}
                        style={{ transitionDelay: isMasking ? '110ms' : '0ms' }}
                        aria-hidden="true"
                      >
                        ••••
                      </span>
                      {!isCollapsing && tokenParts.middle.map((ch, idx) => (
                        <span
                          key={idx}
                          className="um-secret-ch"
                          data-vanished={isMasking ? 'true' : 'false'}
                          style={{
                            transitionDelay: isMasking
                              ? `${Math.round((idx / Math.max(1, tokenParts.middle.length - 1)) * 220)}ms`
                              : '0ms',
                          }}
                        >
                          {ch}
                        </span>
                      ))}
                      <span>{tokenParts.suffix}</span>
                    </span>
                  </span>
                </div>
              </div>

              <div className="space-y-1.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-medium text-[hsl(var(--foreground))]">{t('MCP 地址')}</span>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={isMasking}
                    data-copied={copiedField === 'endpoint' ? 'true' : 'false'}
                    className="h-7 px-2.5 text-xs bg-[hsl(var(--card))] border-[hsl(var(--border))] data-[copied=true]:border-[hsl(var(--unimind-blue)/0.45)] data-[copied=true]:text-[hsl(var(--unimind-blue))]"
                    onClick={() => void handleCopy('endpoint', endpoint)}
                  >
                    <span key={copiedField === 'endpoint' ? 'copied' : 'copy'} className="um-morph-label">
                      {copiedField === 'endpoint'
                        ? <Check size={13} weight="bold" aria-hidden="true" />
                        : <Copy size={13} aria-hidden="true" />}
                      <span>{copiedField === 'endpoint' ? t('已复制') : t('复制')}</span>
                    </span>
                  </Button>
                </div>
                <div className="rounded-lg border border-[hsl(var(--border))] bg-[hsl(var(--card))] px-3 py-2 font-mono text-xs text-[hsl(var(--foreground))] overflow-x-auto">
                  <span className="um-code-line-wrap whitespace-nowrap">
                    <span
                      key={`endpoint-hl-${sweepNonce}`}
                      className="um-code-line-hl"
                      data-sweeping={sweepingField === 'endpoint' ? 'true' : 'false'}
                      aria-hidden="true"
                    />
                    <span className="relative z-[1] select-all">{endpoint}</span>
                  </span>
                </div>
              </div>

              <div className="space-y-1.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="inline-flex items-center gap-1.5 text-xs font-medium text-[hsl(var(--foreground))]">
                    <Code size={13} weight="bold" aria-hidden="true" className="text-[hsl(var(--muted-foreground))]" />
                    {t('Claude / Codex 配置 JSON')}
                  </span>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={isMasking}
                    data-copied={copiedField === 'snippet' ? 'true' : 'false'}
                    className="h-7 px-2.5 text-xs bg-[hsl(var(--card))] border-[hsl(var(--border))] data-[copied=true]:border-[hsl(var(--unimind-blue)/0.45)] data-[copied=true]:text-[hsl(var(--unimind-blue))]"
                    onClick={() => void handleCopy('snippet', mcpConfigSnippet)}
                  >
                    <span key={copiedField === 'snippet' ? 'copied' : 'copy'} className="um-morph-label">
                      {copiedField === 'snippet'
                        ? <Check size={13} weight="bold" aria-hidden="true" />
                        : <Copy size={13} aria-hidden="true" />}
                      <span>{copiedField === 'snippet' ? t('已复制') : t('复制')}</span>
                    </span>
                  </Button>
                </div>
                <pre className="m-0 rounded-lg border border-[hsl(var(--border))] bg-[hsl(var(--card))] px-3 py-2.5 font-mono text-[11.5px] leading-relaxed text-[hsl(var(--foreground))] overflow-x-auto">
                  <code>
                    {snippetLines.map((line, idx) => (
                      <span key={idx} className="um-code-line-wrap whitespace-pre">
                        <span
                          key={`snippet-hl-${sweepNonce}-${idx}`}
                          className="um-code-line-hl"
                          data-sweeping={sweepingField === 'snippet' ? 'true' : 'false'}
                          style={{ animationDelay: `${idx * 26}ms` }}
                          aria-hidden="true"
                        />
                        <span className="relative z-[1]">{isMasking ? line.replace(issuedToken, '••••') : line}</span>
                      </span>
                    ))}
                  </code>
                </pre>
              </div>
              <DialogFooter>
                <Button type="button" size="sm" disabled={isMasking} onClick={handleConfirmSaved}>
                  {t('我已保存，关闭')}
                </Button>
              </DialogFooter>
            </div>
          </div>
        </div>}
      </DialogContent>
    </Dialog>
    {!!connections.data?.length && <>
      <h3 className="um-settings-group-title">{t('已授权连接')}</h3>
      <section className="um-settings-group">
        {connections.data?.map(connection => (
          <div className="um-settings-row" key={connection.id}>
            <div>
              <strong>{connection.name}</strong>
              <p>
                {connection.can_write ? t('读写') : t('只读')}
                {connection.share_notes ? ` · ${t('含笔记')}` : ''}
                {connection.project_name ? ` · ${connection.project_name}` : ''}
              </p>
              <p>{connection.expires_at ? t('有效至 {date}', { date: connection.expires_at.slice(0, 10) }) : t('长期有效')}</p>
              <p>
                {connection.last_used_at
                  ? t('最近使用：{time}', { time: new Date(connection.last_used_at).toLocaleString(getLocale()) })
                  : t('尚未使用')}
              </p>
            </div>
            <Button type="button" variant="outline" disabled={!!busy} onClick={() => void revoke(connection.id)}>{t('断开连接')}</Button>
          </div>
        ))}
      </section>
    </>}
    <ExternalMcpServers />
  </>;
}
