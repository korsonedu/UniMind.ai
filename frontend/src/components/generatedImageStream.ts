export const languages = ['xiaoyu-artifact', 'xiaoyu-image'];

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
