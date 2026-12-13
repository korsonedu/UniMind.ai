import { isValidElement, useCallback, useEffect, useRef, useState, type ComponentPropsWithoutRef, type ReactNode } from 'react';
import { Check, Copy } from '@phosphor-icons/react';
import { ProtectedImage } from './ProtectedImage';
import ReactMarkdown, { type Components, type ExtraProps } from 'react-markdown';
import type { PluggableList } from 'unified';
import remarkMath from 'remark-math';
import remarkGfm from 'remark-gfm';
import rehypeKatex from 'rehype-katex';
import 'katex/dist/katex.min.css';
import { t } from '@/i18n';
import { prefersReducedMotion } from '@/lib/motion';
import { cn } from '@/lib/utils';

interface Props {
  content: string;
  className?: string;
  /** 额外的 remark 插件 */
  extraRemarkPlugins?: PluggableList;
  /** 额外的 rehype 插件 */
  extraRehypePlugins?: PluggableList;
  /** 自定义组件覆盖（如图片渲染） */
  components?: Components;
}

interface HastNodeLike {
  type?: string;
  tagName?: string;
  value?: string;
  properties?: Record<string, unknown>;
  children?: HastNodeLike[];
}

async function copyTextSafe(text: string): Promise<boolean> {
  try {
    if (typeof navigator !== 'undefined' && navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // Fall through to legacy execCommand copy fallback
  }
  try {
    if (typeof document === 'undefined') return false;
    const textarea = document.createElement('textarea');
    textarea.value = text;
    textarea.setAttribute('readonly', '');
    textarea.style.position = 'fixed';
    textarea.style.opacity = '0';
    textarea.style.pointerEvents = 'none';
    document.body.appendChild(textarea);
    textarea.select();
    const ok = typeof document.execCommand === 'function' ? document.execCommand('copy') : false;
    textarea.remove();
    return ok;
  } catch {
    return false;
  }
}

function extractLanguage(className: unknown): string {
  const classes = Array.isArray(className)
    ? className.filter((item): item is string => typeof item === 'string')
    : typeof className === 'string'
      ? className.split(/\s+/)
      : [];
  for (const cls of classes) {
    const match = /^language-([^\s]+)$/.exec(cls);
    if (match?.[1]) return match[1];
  }
  return 'code';
}

function extractClassString(className: unknown): string | undefined {
  if (typeof className === 'string') return className;
  if (Array.isArray(className)) {
    const joined = className.filter((item): item is string => typeof item === 'string').join(' ');
    return joined || undefined;
  }
  return undefined;
}

function extractTextFromHast(node: HastNodeLike | undefined): string {
  if (!node) return '';
  if (node.type === 'text' && typeof node.value === 'string') return node.value;
  if (Array.isArray(node.children)) {
    return node.children.map(extractTextFromHast).join('');
  }
  return '';
}

function extractTextFromReactNode(node: ReactNode): string {
  if (typeof node === 'string' || typeof node === 'number') return String(node);
  if (Array.isArray(node)) return node.map(extractTextFromReactNode).join('');
  if (isValidElement<{ children?: ReactNode }>(node)) {
    return extractTextFromReactNode(node.props.children);
  }
  return '';
}

/**
 * 代码块渲染组件：带语言标签、Morph 复制按钮与逐行 UniMind 蓝选区扫光动效。
 */
export function MarkdownCodeBlock({ node, children, ...props }: ComponentPropsWithoutRef<'pre'> & ExtraProps) {
  const [copied, setCopied] = useState(false);
  const [sweeping, setSweeping] = useState(false);
  const [sweepKey, setSweepKey] = useState(0);
  const copyTimerRef = useRef<number | null>(null);
  const sweepTimerRef = useRef<number | null>(null);

  useEffect(() => () => {
    if (copyTimerRef.current != null) window.clearTimeout(copyTimerRef.current);
    if (sweepTimerRef.current != null) window.clearTimeout(sweepTimerRef.current);
  }, []);

  const hastCode = (node as HastNodeLike | undefined)?.children?.find(
    child => child.type === 'element' && child.tagName === 'code',
  );
  const reactCode = isValidElement<{ className?: string; children?: ReactNode }>(children)
    ? children
    : null;

  const hasCodeChild = Boolean(hastCode) || (reactCode !== null && reactCode.type === 'code');

  const rawCode = hastCode
    ? extractTextFromHast(hastCode)
    : reactCode
      ? extractTextFromReactNode(reactCode.props.children)
      : '';
  const codeText = rawCode.endsWith('\n') ? rawCode.slice(0, -1) : rawCode;
  const lines = codeText.split('\n');
  const language = extractLanguage(hastCode?.properties?.className ?? reactCode?.props.className);
  const codeClassName = extractClassString(hastCode?.properties?.className ?? reactCode?.props.className);

  const handleCopy = useCallback(() => {
    void copyTextSafe(codeText);
    setCopied(true);
    if (copyTimerRef.current != null) window.clearTimeout(copyTimerRef.current);
    copyTimerRef.current = window.setTimeout(() => {
      setCopied(false);
      copyTimerRef.current = null;
    }, 1800);

    if (!prefersReducedMotion()) {
      setSweeping(true);
      setSweepKey(prev => prev + 1);
      if (sweepTimerRef.current != null) window.clearTimeout(sweepTimerRef.current);
      const totalSweepMs = Math.min(lines.length, 40) * 36 + 720;
      sweepTimerRef.current = window.setTimeout(() => {
        setSweeping(false);
        sweepTimerRef.current = null;
      }, totalSweepMs);
    }
  }, [codeText, lines.length]);

  if (!hasCodeChild) {
    return <pre {...props}>{children}</pre>;
  }

  return (
    <div className="um-code-block not-prose">
      <div className="um-code-block-header">
        <span className="font-mono text-[11px] tracking-wide select-none">{language}</span>
        <button
          type="button"
          className="um-code-copy-btn"
          data-copied={copied ? 'true' : 'false'}
          onClick={handleCopy}
          aria-label={copied ? t('已复制') : t('复制')}
        >
          <span key={copied ? 'copied' : 'copy'} className="um-morph-label">
            {copied ? (
              <>
                <Check size={13} weight="bold" aria-hidden="true" />
                <span>{t('已复制')}</span>
              </>
            ) : (
              <>
                <Copy size={13} aria-hidden="true" />
                <span>{t('复制')}</span>
              </>
            )}
          </span>
        </button>
      </div>
      <pre
        {...props}
        className={cn(
          'm-0 overflow-x-auto border-0 bg-transparent rounded-none p-3.5 text-[12.5px] leading-[1.6] font-mono text-foreground',
          props.className,
        )}
      >
        <code className={cn('block bg-transparent p-0 font-mono text-inherit', codeClassName)}>
          {lines.map((line, idx) => (
            <span key={idx} className="um-code-line-wrap">
              <span
                key={`${sweepKey}-${idx}`}
                className="um-code-line-hl"
                data-sweeping={sweeping ? 'true' : 'false'}
                style={sweeping ? { animationDelay: `${Math.min(idx, 40) * 36}ms` } : undefined}
                aria-hidden="true"
              />
              <span className="relative">{line.length > 0 ? line : '\u00A0'}</span>
            </span>
          ))}
        </code>
      </pre>
    </div>
  );
}

/**
 * Markdown 渲染包装组件。
 * 内置 remarkMath + remarkGfm + rehypeKatex，消除项目中重复的 react-markdown 配置。
 */
export function MarkdownContent({
  content,
  className,
  extraRemarkPlugins,
  extraRehypePlugins,
  components,
}: Props) {
  const wrapperRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const root = wrapperRef.current;
    if (!root) return;

    const cleanups: Array<() => void> = [];
    const timers = new Set<number>();
    const mathBlocks = Array.from(root.querySelectorAll<HTMLElement>('.katex-display'));

    for (const block of mathBlocks) {
      const annotation = block.querySelector('annotation[encoding="application/x-tex"]');
      const tex = annotation?.textContent?.trim();
      if (!tex) continue;
      if (block.querySelector('.um-math-copy-btn')) continue;

      const addedWrapClass = !block.classList.contains('um-math-copy-wrap');
      if (addedWrapClass) block.classList.add('um-math-copy-wrap');

      const hl = document.createElement('span');
      hl.className = 'um-code-line-hl';
      hl.setAttribute('aria-hidden', 'true');
      hl.dataset.sweeping = 'false';
      hl.style.borderRadius = '0.625rem';

      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'um-code-copy-btn um-math-copy-btn';
      btn.dataset.copied = 'false';
      btn.textContent = t('复制');
      btn.setAttribute('aria-label', t('复制'));
      btn.title = 'TeX';

      let resetTimer: number | null = null;
      let sweepTimer: number | null = null;

      const onClick = (event: MouseEvent) => {
        event.stopPropagation();
        void copyTextSafe(tex);
        btn.dataset.copied = 'true';
        btn.textContent = t('已复制');
        btn.setAttribute('aria-label', t('已复制'));

        if (resetTimer != null) {
          window.clearTimeout(resetTimer);
          timers.delete(resetTimer);
        }
        resetTimer = window.setTimeout(() => {
          btn.dataset.copied = 'false';
          btn.textContent = t('复制');
          btn.setAttribute('aria-label', t('复制'));
          if (resetTimer != null) timers.delete(resetTimer);
          resetTimer = null;
        }, 1600);
        timers.add(resetTimer);

        if (!prefersReducedMotion()) {
          hl.dataset.sweeping = 'false';
          void hl.offsetWidth;
          hl.dataset.sweeping = 'true';
          if (sweepTimer != null) {
            window.clearTimeout(sweepTimer);
            timers.delete(sweepTimer);
          }
          sweepTimer = window.setTimeout(() => {
            hl.dataset.sweeping = 'false';
            if (sweepTimer != null) timers.delete(sweepTimer);
            sweepTimer = null;
          }, 740);
          timers.add(sweepTimer);
        }
      };

      btn.addEventListener('click', onClick);
      block.appendChild(hl);
      block.appendChild(btn);

      cleanups.push(() => {
        btn.removeEventListener('click', onClick);
        btn.remove();
        hl.remove();
        if (addedWrapClass) block.classList.remove('um-math-copy-wrap');
      });
    }

    return () => {
      timers.forEach(id => window.clearTimeout(id));
      timers.clear();
      cleanups.forEach(fn => fn());
    };
  }, [content]);

  return (
    <div ref={wrapperRef} className={className}>
      <ReactMarkdown
        remarkPlugins={[remarkMath, remarkGfm, ...(extraRemarkPlugins || [])]}
        rehypePlugins={[rehypeKatex, ...(extraRehypePlugins || [])]}
        components={{
          img: input => {
            const props = { ...input };
            delete props.node;
            return <ProtectedImage {...props} />;
          },
          pre: MarkdownCodeBlock,
          ...components,
        }}
      >
        {content}
      </ReactMarkdown>
    </div>
  );
}
