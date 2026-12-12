import type { FloatingContext } from '../src/lib/desktop';
import { selectionText } from './selection';

export function parseAskLink(value: string): FloatingContext | undefined {
  if (!value.startsWith('unimind://ask?') || value.length > 65536 || /[\s#\\]/.test(value)) return;
  try {
    // URLSearchParams replaces malformed UTF-8 instead of rejecting it.
    decodeURIComponent(value);
    const { searchParams } = new URL(value);
    for (const key of searchParams.keys()) {
      if (!['text', 'title', 'url'].includes(key) || searchParams.getAll(key).length !== 1) return;
    }
    const text = selectionText(searchParams.get('text'));
    const title = Array.from(searchParams.get('title')?.trim() ?? '').slice(0, 240).join('');
    const page = searchParams.get('url');
    if (!text) return;
    for (const character of text + title) {
      const code = character.charCodeAt(0);
      if (code <= 0x08 || code === 0x0b || code === 0x0c || (code >= 0x0e && code <= 0x1f) || code === 0x7f) return;
    }
    if (page) {
      const target = new URL(page);
      if (page.length > 2048 || /[\s\\]/.test(page) || !/^https?:\/\//i.test(page)
        || !target.hostname || target.username || target.password) return;
    }
    return {
      text,
      quickContext: { source: 'desktop_deep_link', selected_text: text,
        ...(title ? { page_title: title } : {}), ...(page ? { page_url: page } : {}) },
    };
  } catch {
    return;
  }
}

function isLocalHost(hostname: string): boolean {
  return ['localhost', '127.0.0.1', '[::1]'].includes(hostname);
}

export function isLoopbackSource(value: string): boolean {
  try {
    const url = new URL(value);
    return !url.username && !url.password && ['http:', 'https:'].includes(url.protocol)
      && isLocalHost(url.hostname);
  } catch {
    return false;
  }
}

export function validSource(value: string, development: boolean): boolean {
  try {
    const url = new URL(value);
    if (url.username || url.password) return false;
    if (url.protocol === 'https:') return true;
    return development && url.protocol === 'http:'
      && isLocalHost(url.hostname);
  } catch {
    return false;
  }
}

export function sameOrigin(source: string, target: string): boolean {
  try {
    const origin = new URL(source);
    const next = new URL(target);
    return !next.username && !next.password && origin.origin === next.origin;
  } catch {
    return false;
  }
}

export function validResource(source: string, target: string, development: boolean): boolean {
  if (!validSource(target, development)) return false;
  try {
    return new URL(target).protocol === 'https:' || sameOrigin(source, target);
  } catch {
    return false;
  }
}
