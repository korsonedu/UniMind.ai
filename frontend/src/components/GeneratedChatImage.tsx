import DOMPurify from 'dompurify';
import { useEffect, useRef, useState, type SyntheticEvent } from 'react';
import type { Components } from 'react-markdown';
import { t } from '@/i18n';
import figureStyles from './GeneratedChatImage.css?inline';
import { renderChatImagePlot } from './chatImagePlot';

const languages = ['xiaoyu-artifact', 'xiaoyu-image'];
const frameStyles = '*{box-sizing:border-box}body{display:flow-root;margin:0;font-family:system-ui,sans-serif}figure{margin:0}';

function readImage(source: string, legacy: boolean) {
  if (source.length > 20_000) return null;
  const clean = DOMPurify.sanitize(source, {
    RETURN_DOM: true,
    FORCE_BODY: true,
    ALLOWED_TAGS: ['style', 'main', 'article', 'header', 'footer', 'figure', 'figcaption', 'div', 'span',
      'section', 'h1', 'h2', 'h3', 'h4', 'p', 'b', 'i', 'strong', 'em', 'small', 'sup', 'sub',
      'blockquote', 'ul', 'ol', 'li', 'dl', 'dt', 'dd', 'table', 'caption', 'thead', 'tbody', 'tr', 'th', 'td', 'br', 'hr'],
    ALLOWED_ATTR: ['id', 'class', 'style', 'role', 'lang', 'dir', 'scope', 'colspan', 'rowspan',
      'data-chart', 'data-domain', 'data-x-label', 'data-y-label', 'data-series', 'data-line', 'data-points', 'data-intersection',
      'data-equal-scale', 'data-quadratic', 'data-point', 'data-vector', 'data-vector-scale', 'data-vector-label'],
    ALLOW_DATA_ATTR: false,
    // Chart series labels are read as text, including labels such as "C: y=x²".
    ADD_URI_SAFE_ATTR: ['data-series'],
  });
  if (!clean || clean.querySelectorAll('*').length > 180) return null;
  const styles = Array.from(clean.querySelectorAll('style'), node => {
    node.remove();
    return node.outerHTML;
  }).join('');
  const root = legacy ? clean.querySelector('figure') : clean;
  if (!root?.childElementCount) return null;
  const charts = Array.from(root.querySelectorAll<HTMLElement>('[data-chart]'));
  if (!charts.every(renderChatImagePlot)) return null;
  const heading = root.querySelector('figcaption, h1, h2, h3');
  const title = (heading?.textContent || root.firstElementChild?.getAttribute('aria-label'))?.trim().slice(0, 120)
    || t('小宇生成的图片');
  const markup = legacy ? root.outerHTML : root.innerHTML;
  const css = frameStyles + (legacy || charts.length ? figureStyles : '');
  const document = `<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<style>${css}</style>${styles}</head><body>${markup}</body></html>`;
  return { title, document };
}

function ImageFrame({ title, document }: { title: string; document: string }) {
  const [height, setHeight] = useState(180);
  const resizeObserver = useRef<ResizeObserver | null>(null);
  useEffect(() => () => resizeObserver.current?.disconnect(), []);

  const measure = ({ currentTarget }: SyntheticEvent<HTMLIFrameElement>) => {
    resizeObserver.current?.disconnect();
    const body = currentTarget.contentDocument?.body;
    if (!body) return;
    const update = () => setHeight(Math.min(1200, Math.ceil(body.getBoundingClientRect().height)));
    resizeObserver.current = new ResizeObserver(update);
    resizeObserver.current.observe(body);
    update();
  };

  // Same-origin access is for measurement. Scripts remain disabled in the frame.
  return <iframe title={title} srcDoc={document} sandbox="allow-same-origin" referrerPolicy="no-referrer"
    width={640} height={height} className="not-prose my-2 block max-w-full rounded-xl border-0" onLoad={measure} />;
}

function ImageArtifact({ title, document }: { title: string; document: string }) {
  const [open, setOpen] = useState(true);
  return <details open={open} onToggle={event => setOpen(event.currentTarget.open)} className="not-prose my-2 max-w-full">
    <summary className="w-fit cursor-pointer px-1 py-1 text-xs text-muted-foreground">
      {open ? t('收起图示') : t('展开图示：{0}', { 0: title })}
    </summary>
    {open && <ImageFrame title={title} document={document} />}
  </details>;
}

export const GeneratedImageBlock: NonNullable<Components['pre']> = ({ node, ...props }) => {
  const code = node?.children[0];
  if (code?.type !== 'element' || code.tagName !== 'code') return <pre {...props} />;
  const classes = code.properties.className;
  const language = languages.find(value => Array.isArray(classes) && classes.includes(`language-${value}`));
  if (!language) return <pre {...props} />;
  const source = code.children[0];
  const image = source?.type === 'text' ? readImage(source.value.trim(), language === 'xiaoyu-image') : null;
  if (!image) return <p>{t('这张图片未能生成，可以请小宇重画。')}</p>;
  return <ImageArtifact {...image} />;
};

export function generatedImageStream(content: string) {
  let open = '';
  for (const match of content.matchAll(/^ {0,3}(`{3,}|~{3,})([^\r\n]*)/gm)) {
    const [, fence, info] = match;
    const label = info.trim();
    if (open) {
      if (fence[0] === open[0] && fence.length >= open.length && !label) open = '';
      continue;
    }
    if (languages.includes(label)) return { text: content.slice(0, match.index), pending: true };
    if (languages.some(language => language.startsWith(label)) && match.index + match[0].length === content.length) {
      return { text: content.slice(0, match.index), pending: false };
    }
    open = fence;
  }
  return { text: content, pending: false };
}
