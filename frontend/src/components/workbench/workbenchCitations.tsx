import { createContext, useMemo, type ComponentType } from 'react';
import { t } from '@/i18n';
import type { Root, RootContent, Text } from 'mdast';
import type { Components } from 'react-markdown';
import type { Plugin } from 'unified';
import type { ProjectSourceSummary, SourceAnchor, SourcePassage, WorkbenchCitation } from '@/types/workbench';
import { AssetCitationLink, CitationPill, type AssetCitation } from './CitationPill';

export function useGraphMentions(blocks?: readonly { id: number; shortTitle: string }[]) {
  return useMemo(() => blocks && graphMentions(blocks), [blocks]);
}

function graphMentions(blocks: readonly { id: number; shortTitle: string }[]) {
  const ids = new Map<string, number | undefined>();
  for (const block of blocks) {
    const name = block.shortTitle.trim();
    if (name.length >= 2) ids.set(name, ids.has(name) ? undefined : block.id);
  }
  if (!ids.size) return;
  const names = [...ids.keys()].sort((a, b) => b.length - a.length)
    .map(name => name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
  return { ids, pattern: new RegExp('(' + names.join('|') + ')', 'g') };
}

export type GraphPassage = SourceAnchor & { blockId: number; blockTitle: string };

export interface WorkbenchCitationContextValue {
  readerAnchor?: SourceAnchor | null;
  passages?: GraphPassage[];
  onPassages?: (passages: GraphPassage[]) => void;
  graph?: ReturnType<typeof graphMentions> & { locate: (id: number) => void };
  conversationId: string;
  projectId?: number;
  projectSources?: readonly ProjectSourceSummary[];
  onSelect: (anchor: SourceAnchor) => void;
  ask?: (passage: SourcePassage, image?: string) => void;
  passageQuestions?: { passage: SourcePassage; id: number; text: string }[];
  revisit?: (id: number) => void;
}

export const WorkbenchCitationContext = createContext<WorkbenchCitationContextValue | null>(null);

const keyPattern = String.raw`(?:S\d+#C\d+(?:[LT]\d+)?|[NAW]\d+#L\d+|V\d+#T\d+)`;
const marker = new RegExp(String.raw`\[(${keyPattern}(?:\s*[,，]\s*${keyPattern})*)\]`, 'g');
const trailingMarker = /\[(?:[SNAVW]\d+#(?:[CLT]\d+[LT]?\d*)?\s*[,，]\s*)*[SNAVW]\d*(?:#[CLT]?\d*[LT]?\d*)?$/;

export function stripStreamingCitations(content: string) {
  return content.replace(marker, '').replace(trailingMarker, '');
}

export function splitCitationMarkers(content: string) {
  const parts: (string | { keys: string[] })[] = [];
  let start = 0;
  for (const match of content.matchAll(marker)) {
    if (start < match.index) parts.push(content.slice(start, match.index));
    parts.push({ keys: match[1].split(/\s*[,，]\s*/) });
    start = match.index + match[0].length;
  }
  if (start < content.length) parts.push(content.slice(start));
  return parts;
}

const remarkWorkbenchCitations = (graph: WorkbenchCitationContextValue['graph']): Plugin<[], Root> => () => tree => {
  const mentioned = new Set<number>();
  function linkBlocks(text: string): RootContent[] {
    if (!graph) return [{ type: 'text', value: text }];
    return text.split(graph.pattern).map((value, i) => {
      const id = i % 2 ? graph.ids.get(value) : undefined;
      if (id === undefined || mentioned.has(id)) return { type: 'text', value } satisfies Text;
      mentioned.add(id);
      return { type: 'emphasis', children: [{ type: 'text', value }],
        data: { hName: 'span', hProperties: { 'data-graph-mention': value } } };
    });
  }
  function transform(node: Root | RootContent) {
    if (!('children' in node) || node.type === 'link' || node.type === 'linkReference') return;
    const children: RootContent[] = node.children;
    const transformed = children.flatMap((child): RootContent[] => {
      if (child.type !== 'text') {
        transform(child);
        return [child];
      }
      if (!child.value.includes('[')) return graph ? linkBlocks(child.value) : [child];
      return splitCitationMarkers(child.value).flatMap((part): RootContent[] => {
        if (typeof part === 'string') return linkBlocks(part);
        return part.keys.map(key => ({
          type: 'emphasis', children: [],
          data: { hName: 'span', hProperties: { 'data-workbench-cite': key } },
        }));
      });
    });
    children.splice(0, children.length, ...transformed);
  }
  transform(tree);
};

export function workbenchCitationMarkdown(citations: WorkbenchCitation[], context: WorkbenchCitationContextValue | null, components?: Components, assets: AssetCitation[] = []) {
  const byKey = new Map(citations.map(citation => [citation.cite_key, citation]));
  const assetsByKey = new Map(assets.map(citation => [citation.key, citation]));
  return {
    extraRemarkPlugins: [remarkWorkbenchCitations(context?.graph)],
    components: {
      ...components,
      span: props => {
        const mention = props.node?.properties['data-graph-mention'];
        const graph = context?.graph;
        const id = typeof mention === 'string' && graph?.ids.get(mention);
        if (graph && typeof id === 'number') return <button type="button" title={t('在知识图谱中定位')}
          className="cursor-pointer text-primary underline decoration-dotted underline-offset-4 hover:decoration-solid"
          onClick={() => graph.locate(id)}>{props.children}</button>;
        const key = props.node?.properties['data-workbench-cite'];
        if (typeof key === 'string') {
          const asset = assetsByKey.get(key);
          if (asset) return <AssetCitationLink citation={asset} />;
          const citation = byKey.get(key);
          return citation && context ? <CitationPill citation={citation} {...context} /> : null;
        }
        const Span = components?.span as ComponentType<typeof props> | undefined;
        if (Span) return <Span {...props} />;
        const attributes = { ...props };
        delete attributes.node;
        return <span {...attributes} />;
      },
    } satisfies Components,
  };
}
