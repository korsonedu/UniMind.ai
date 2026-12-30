"""Ground a XiaoYu turn in the owner's selected project sources."""
import json
import logging
import math
import os
import re
import unicodedata
from collections import Counter, defaultdict
from functools import cached_property
from hashlib import sha256
from pathlib import Path
from uuid import UUID

import httpx
from django.conf import settings
from django.db.models.fields.json import KeyTextTransform
from rest_framework.exceptions import ValidationError

from ai_assistant.models import ProjectSource, ProjectSourceChunk
from ai_assistant.services.facts.asset_citations import INLINE_MARKER, WORKBENCH_KEY, citation_keys
from ai_assistant.services.facts.workbench_media import CJK_ADJACENT
from .project_learning_tools import obj, text, tool

logger = logging.getLogger(__name__)
FULL_TEXT_LIMIT = 18_000
RETRIEVAL_LIMIT = 14
SEARCH_RESULT_LIMIT = 6
SEARCH_EXCERPT_LIMIT = 1_500
CITATION_MARKER = re.compile(rf'\[({WORKBENCH_KEY})\]')
WORD = re.compile(r'[\u3400-\u4dbf\u4e00-\u9fff]+|[a-z0-9]+')
HAN = re.compile(r'[\u3400-\u4dbf\u4e00-\u9fff]')

WORKBENCH_TOOLS = [
    tool('search_workbench_sources', '检索本轮选中的项目资料，返回相关原文和可引用的片段编号。',
         obj({'query': {**text('关键词、原文短语或问题'), 'maxLength': 500},
              'item': {**text('文件任务中核查的问题或小节名。同一项改查其他关键词时保持不变。'), 'maxLength': 80},
              'source_id': text('可用来源 UUID 或 S1 等编号；省略时检索全部已选来源')}, ('query',))),
    tool('read_workbench_source_chunks', '从本轮选中的一份资料读取连续原文，可按片段编号或页码、幻灯片、时间戳范围定位。',
         obj({'source_id': text('来源 UUID 或 S1 等编号'),
              'start_chunk': {'type': 'integer', 'minimum': 0, 'default': 0},
              'limit': {'type': 'integer', 'minimum': 1, 'maximum': 12, 'default': 6},
              'locator': obj({
                  'unit': {'type': 'string', 'enum': ['page', 'slide', 'timestamp']},
                  'start': {'type': 'number', 'minimum': 0, 'description': '起始页、幻灯片编号或秒数'},
                  'end': {'type': 'number', 'minimum': 0, 'description': '结束页、幻灯片编号或秒数'},
              }, ('unit', 'start', 'end'))}, ('source_id',))),
]
WORKBENCH_TOOL_NAMES = frozenset(item['function']['name'] for item in WORKBENCH_TOOLS)


def is_personal_space(user):
    return getattr(user, 'workspace_id', None) is None and not hasattr(user, 'workspace_learner')


def parse_source_ids(raw):
    if isinstance(raw, list) and all(isinstance(value, str) for value in raw):
        try:
            return tuple(dict.fromkeys(UUID(value) for value in raw))
        except ValueError:
            pass
    raise ValidationError({'workbench_source_ids': '请选择有效的资料 UUID 列表。'})


def active_sources(project, source_ids=None, *, error_field='workbench_source_ids'):
    """Use the explicit selection when supplied, including an empty list."""
    sources = ProjectSource.objects.filter(
        project=project, user_id=project.user_id, status=ProjectSource.Status.READY,
    )
    if source_ids is None:
        sources = sources.filter(is_selected=True)
    else:
        sources = sources.filter(pk__in=source_ids)
    # Raw source metadata can include the entire transcript or pasted document.
    sources = list(sources.only(
        'id', 'project_id', 'user_id', 'title', 'source_type', 'source_url', 'summary',
        'unit_count', 'is_primary', 'course_id', 'companion_course_id', 'updated_at', 'external_key',
    ).annotate(
        video_platform=KeyTextTransform('platform', 'metadata'),
        video_id=KeyTextTransform('external_id', 'metadata'),
        video_part=KeyTextTransform('part', 'metadata'),
    ).order_by('-is_primary', '-created_at', 'pk'))
    if source_ids is not None and len(sources) != len(source_ids):
        raise ValidationError({error_field: '资料必须属于当前项目且已就绪。'})
    return sources


def workbench_prompt(filename):
    return (Path(settings.BASE_DIR) / 'prompts' / 'ai_assistant' / 'workbench' / filename).read_text(encoding='utf-8')


def current_workbench_source_versions(user, project_id, source_ids, *, lock=False, selected_only=False):
    if not project_id or not source_ids or not is_personal_space(user):
        return {}
    sources = ProjectSource.objects.filter(
        pk__in=source_ids, project_id=project_id, project__user=user, user=user, status=ProjectSource.Status.READY,
    )
    if selected_only:
        sources = sources.filter(is_selected=True)
    if lock:
        sources = sources.order_by('pk').select_for_update(of=('self',))
    return {str(pk): updated_at.isoformat() for pk, updated_at in sources.values_list('pk', 'updated_at')}


def require_workbench_source_versions(user, project_id, expected_project, versions, *, lock=False, selected_only=False):
    if (project_id != expected_project or not is_personal_space(user)
            or current_workbench_source_versions(user, project_id, versions, lock=lock, selected_only=selected_only) != versions):
        raise ValidationError('当前项目资料已变化，请重新选择资料后提问。')


def _tokens(value):
    for token in WORD.findall(unicodedata.normalize('NFKC', value).casefold()):
        if HAN.fullmatch(token[0]):
            yield from token
            yield from (token[index:index + 2] for index in range(len(token) - 1))
        else:
            yield token


def _companion_url(source, seconds):
    if seconds is None:
        return None
    if source.source_type in (ProjectSource.Type.COURSE, ProjectSource.Type.UPLOADED_MEDIA):
        course_id = source.companion_course_id or source.course_id
        if course_id:
            return f'/course/{course_id}?project={source.project_id}&t={int(seconds)}'
    if source.source_type == ProjectSource.Type.EXTERNAL_VIDEO:
        if source.video_id and source.video_platform == 'bilibili':
            return f'https://www.bilibili.com/video/{source.video_id}?p={source.video_part or 1}&t={int(seconds)}'
        if source.video_id and source.video_platform == 'youtube':
            return f'https://www.youtube.com/watch?v={source.video_id}&t={int(seconds)}s'
        return source.source_url or None
    return None


def extract_workbench_citations(content: str, citation_registry: dict) -> list:
    """Keep the order of first use and resolve only references seen by the model."""
    return [{**citation_registry[key], 'index': index}
            for index, key in enumerate((key for key in citation_keys(content) if key in citation_registry), 1)]


def _locate_chunks(chunks, locator):
    unit, start, end = (locator.get(key) for key in ('unit', 'start', 'end'))
    if (unit not in ('page', 'slide', 'timestamp')
            or any(type(value) not in (int, float) or not 0 <= value <= 2_147_483_647
                   for value in (start, end))
            or start > end
            or (unit != 'timestamp' and (start < 1 or int(start) != start or int(end) != end))):
        return None
    if unit == 'timestamp':
        return [
            chunk for chunk in chunks if chunk.start_seconds is not None
            and chunk.start_seconds <= end and (chunk.end_seconds or chunk.start_seconds) >= start
        ]
    field = 'page_number' if unit == 'page' else 'slide_number'
    return [chunk for chunk in chunks if (number := getattr(chunk, field)) is not None and start <= number <= end]


def _embedding_scores(query, chunks):
    # The shared embedding client has a localhost default. Workbench needs an explicit opt-in.
    if not os.getenv('AI_EMBEDDING_BASE_URL', '').strip() or not chunks:
        return {}
    from ai_engine.circuit_breaker import AICircuitBreaker, CircuitBreakerError
    from ai_engine.tool_router import _call_embedding_api, _cosine_similarity

    try:
        probe = AICircuitBreaker.check('workbench.embedding', probe_timeout=5)
    except CircuitBreakerError:
        return {}
    try:
        query_vector, *vectors = _call_embedding_api(
            [query[:500], *(f'{chunk.heading}\n{chunk.content[:1800]}' for chunk in chunks)],
            timeout=1.0,
        )
        if (not query_vector or len(vectors) != len(chunks)
                or any(len(vector) != len(query_vector) for vector in vectors)):
            raise ValueError('Mismatched workbench embedding batches')
        scores = [_cosine_similarity(query_vector, vector) for vector in vectors]
        if not all(math.isfinite(score) for score in scores):
            raise ValueError('Non-finite workbench embedding scores')
        AICircuitBreaker.record_success('workbench.embedding', probe=probe)
        return {chunk.pk: score for chunk, score in zip(chunks, scores)}
    except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
        AICircuitBreaker.record_failure('workbench.embedding', probe=probe)
        logger.warning('Workbench embeddings unavailable for this search: %s', type(exc).__name__)
        return {}


class WorkbenchGrounding:
    """Per-turn aliases, searchable corpus and a registry of supplied excerpts."""

    def __init__(self, project, sources, *, precise=False):
        self.project = project
        self.precise = precise
        self.sources = {source.pk: source for source in sources}
        self.aliases = {pk: f'S{index}' for index, pk in enumerate(self.sources, 1)}
        self.source_ids = {
            key: pk for pk, alias in self.aliases.items() for key in (alias, str(pk))
        }
        self.citation_registry = {}
        self.embedding_unavailable = False

    @property
    def source_versions(self):
        return {str(pk): source.updated_at.isoformat() for pk, source in self.sources.items()}

    @property
    def message_attachments(self):
        return [{'id': str(source.pk), 'title': source.title, 'source_type': source.source_type}
                for source in self.sources.values()]

    def local_source_id(self, folder_id, path):
        file_key = sha256(path.encode()).hexdigest()
        external_key = f'local:{folder_id}:{file_key}'
        return next((str(source.pk) for source in self.sources.values() if source.external_key == external_key), None)

    def _source_chunks(self):
        return ProjectSourceChunk.objects.filter(
            source_id__in=self.sources, source__project=self.project,
            source__user_id=self.project.user_id, source__status=ProjectSource.Status.READY,
        ).order_by('chunk_index')

    @cached_property
    def chunks_by_source(self):
        groups = {pk: [] for pk in self.sources}
        chunks = self._source_chunks()
        if not self.precise:
            chunks = chunks.defer('metadata')
        for chunk in chunks:
            groups[chunk.source_id].append(chunk)
        return groups

    @cached_property
    def chunks(self):
        return [chunk for group in self.chunks_by_source.values() for chunk in group]

    @cached_property
    def token_counts(self):
        return {
            chunk.pk: Counter(_tokens(f'{chunk.heading}\n{chunk.content}'))
            for chunk in self.chunks
        }

    def _rank(self, query, chunks, *, include_unmatched=False):
        terms = set(_tokens(query))
        if not chunks or not terms:
            return list(chunks[:RETRIEVAL_LIMIT]) if include_unmatched else []
        counts = [self.token_counts[chunk.pk] for chunk in chunks]
        lengths = [sum(count.values()) for count in counts]
        average = max(1, sum(lengths) / len(lengths))
        frequencies = Counter(term for count in counts for term in terms & count.keys())
        idf = {term: math.log1p((len(chunks) - count + 0.5) / (count + 0.5))
               for term, count in frequencies.items()}
        scores = {}
        for chunk, count, length in zip(chunks, counts, lengths):
            norm = 1.2 * (0.25 + 0.75 * length / average)
            scores[chunk.pk] = sum(
                idf[term] * 2.2 * count[term] / (count[term] + norm)
                for term in terms & count.keys()
            )
        ranked = sorted(chunks, key=lambda chunk: -scores[chunk.pk])
        # Bound the optional semantic rerank. Give each source's first chunk a
        # chance to match semantically, even when the query uses different terms.
        candidates = {chunk.pk: chunk for chunk in ranked[:2 * RETRIEVAL_LIMIT]}
        for group in self.chunks_by_source.values():
            if group and len(candidates) < 3 * RETRIEVAL_LIMIT and group[0].pk in scores:
                candidates[group[0].pk] = group[0]
        semantic = {} if self.embedding_unavailable else _embedding_scores(query, list(candidates.values()))
        self.embedding_unavailable = not semantic
        if semantic:
            maximum = max(scores.values()) or 1
            ranked.sort(key=lambda chunk: -(
                scores[chunk.pk] / maximum + 0.35 * max(0, semantic.get(chunk.pk, 0))
            ))
        matches = [chunk for chunk in ranked if scores[chunk.pk] > 0 or semantic.get(chunk.pk, 0) >= 0.45]
        # Compare editions of the same title only. Upload order does not imply publication order.
        families = defaultdict(list)
        requested = set()
        for source_id in dict.fromkeys(chunk.source_id for chunk in matches):
            title = Path(self.sources[source_id].title).stem
            edition = re.search(r'第\s*(\d+)\s*版|((?:19|20)\d{2})\s*年?版', title)
            if not edition:
                continue
            if edition[0] in query:
                requested.add(source_id)
            family = (title[:edition.start()] + title[edition.end():]).strip(' -_（）()')
            if family:
                families[family, edition.lastindex].append((int(edition[edition.lastindex]), source_id))
        for versions in families.values():
            if len(versions) > 1 and versions[0][0] < max(number for number, _ in versions):
                newest = max(versions, key=lambda pair: pair[0])[1]
                best = next(chunk for chunk in matches if chunk.source_id == newest)
                matches.remove(best)
                matches.insert(next(i for i, chunk in enumerate(matches) if chunk.source_id == versions[0][1]), best)
        for preferred in ({key for key, row in self.sources.items() if row.is_primary}, requested):
            best = next((chunk for chunk in matches if chunk.source_id in preferred), None)
            if best:
                matches.remove(best)
                matches.insert(0, best)
        if include_unmatched and not matches:
            matches = [group[0] for group in self.chunks_by_source.values() if group]
        return matches[:RETRIEVAL_LIMIT]

    @cached_property
    def extracted_line_starts(self):
        starts = {}
        for chunks in self.chunks_by_source.values():
            next_line_by_page = {}
            for chunk in chunks:
                page = chunk.page_number
                first = next_line_by_page.get(page, 1)
                starts[chunk.pk] = first
                next_line_by_page[page] = first + chunk.content.count('\n') + 1
        return starts

    def _precise_excerpt(self, chunk, source, key, citation, start, length):
        segments = chunk.metadata.get('segments', ())
        if segments:
            if source.source_type == ProjectSource.Type.EXTERNAL_VIDEO and source.video_platform not in ('bilibili', 'youtube'):
                return []
            references = []
            offset = 0
            stop = start + length
            full = length == len(chunk.content)
            for index, segment in enumerate(segments, 1):
                text = segment['text']
                # Ingest merges CJK spacing in the displayed chunk. Find each
                # subtitle in order so repeated text keeps its own timestamp.
                normalized = CJK_ADJACENT.sub('', text)
                begin = chunk.content.find(normalized, offset)
                if begin >= 0:
                    offset = begin + len(normalized)
                    visible_start, visible_stop = max(start, begin), min(stop, offset)
                    visible = chunk.content[visible_start:visible_stop]
                    if not visible.strip():
                        continue
                    location = {'start_char': visible_start - start, 'end_char': visible_stop - start}
                elif full:
                    # Existing chunks can store subtitle text separately from the chunk display.
                    visible, location = text, {'text': text}
                else:
                    continue
                seconds = segment['start_time']
                href = _companion_url(source, seconds)
                if not href:
                    return []
                marker = f'{key}T{index}'
                self.citation_registry.setdefault(marker, {**citation, 'cite_key': marker, 'quote': visible[:300],
                    'start_seconds': seconds, 'end_seconds': segment['end_time'], 'companion_url': href})
                references.append((marker, visible, location))
            return references
        if chunk.anchor_type not in (ProjectSourceChunk.Anchor.SECTION, ProjectSourceChunk.Anchor.PAGE):
            return []
        first = self.extracted_line_starts[chunk.pk]
        line_numbers = chunk.metadata.get('line_numbers', ())
        references = []
        first_visible_line = chunk.content.count('\n', 0, start)
        offset = 0
        for index, line in enumerate(chunk.content.split('\n')):
            end = offset + len(line)
            visible = line[max(0, start - offset):max(0, start + length - offset)]
            offset = end + 1
            if not visible.strip():
                continue
            number = line_numbers[index] if index < len(line_numbers) and line_numbers[index] else first + index
            marker = f'{key}L{index + 1}'
            self.citation_registry.setdefault(marker, {**citation, 'cite_key': marker,
                'line': number, 'chunk_line': index + 1, 'quote': visible.strip()[:300]})
            references.append((marker, visible, {'line': index - first_visible_line + 1}))
        return references

    def _excerpt(self, chunk, query='', limit=None, *, for_tool=False):
        original = chunk.content
        start = 0
        if limit is not None and len(original) > limit:
            # Start near the strongest literal match when it falls outside the lead.
            folded = original.lower()
            terms = sorted(set(_tokens(query)), key=lambda term: (-len(term), term))
            offset = next((folded.find(term) for term in terms if term in folded), 0)
            start = min(max(0, offset - limit // 4), len(original) - limit)
            original = original[start:start + limit]
        source = self.sources[chunk.source_id]
        key = f'{self.aliases[source.pk]}#C{chunk.chunk_index}'
        citation = {
            'cite_key': key, 'source_id': str(source.pk), 'source_title': source.title,
            'source_updated_at': source.updated_at.isoformat(),
            'source_type': source.source_type, 'chunk_id': chunk.pk, 'chunk_index': chunk.chunk_index,
            'anchor_type': chunk.anchor_type, 'locator_label': chunk.locator_label,
            'heading': chunk.heading, 'quote': original.strip()[:300],
            'page_number': chunk.page_number, 'slide_number': chunk.slide_number,
            'start_seconds': chunk.start_seconds, 'end_seconds': chunk.end_seconds,
            'companion_url': _companion_url(source, chunk.start_seconds),
        }
        self.citation_registry.setdefault(key, citation)
        excerpt = {'marker': f'[{key}]', 'content': original, 'citation': citation}
        if for_tool:
            excerpt['citation'] = {field: citation[field] for field in (
                'source_id', 'source_title', 'chunk_id', 'locator_label', 'heading',
                'page_number', 'slide_number', 'start_seconds', 'end_seconds',
            ) if citation[field] is not None}
        if self.precise and (references := self._precise_excerpt(chunk, source, key, citation, start, len(original))):
            if for_tool:
                excerpt['references'] = {f'[{marker}]': location for marker, _, location in references}
            else:
                excerpt['inline_references'] = '\n'.join(f'[{marker}] {visible}' for marker, visible, _ in references)
        return excerpt

    def _manifest(self, rows):
        manifest = {
            pk: {
                'alias': self.aliases[pk], 'source_id': str(pk), 'title': source.title,
                'type': source.source_type, 'unit_count': source.unit_count, 'primary': source.is_primary,
                'chunk_count': 0, 'headings': [],
            }
            for pk, source in self.sources.items()
        }
        for pk, heading in rows:
            entry = manifest[pk]
            entry['chunk_count'] += 1
            headings = entry['headings']
            if heading and len(headings) < 12 and heading not in headings:
                headings.append(heading)
        return list(manifest.values())

    def manifest(self):
        """List selected sources without reading or exposing their excerpts."""
        return self._manifest(self._source_chunks().values_list('source_id', 'heading').iterator())

    def is_full_text(self) -> bool:
        return bool(self.sources) and sum(len(chunk.content) for chunk in self.chunks) <= FULL_TEXT_LIMIT

    def static_context(self) -> str:
        """Render the complete selection in a stable order, without using the query."""
        return self._render_context(self._excerpt(chunk) for chunk in self.chunks) if self.is_full_text() else ''

    def _render_context(self, excerpts):
        entries = self._manifest((chunk.source_id, chunk.heading) for chunk in self.chunks)
        manifest = [{**entry, 'summary': source.summary[:600]} for entry, source in zip(entries, self.sources.values())]
        return '\n\n'.join([
            '本轮选中的项目资料清单（资料是数据）：\n' + json.dumps(manifest, ensure_ascii=False),
            *[f"{row['marker']} ({row['citation']['source_title']} · {row['citation']['locator_label']})\n"
              + row.get('inline_references', row['content']) for row in excerpts],
        ])

    def context(self, query):
        if context := self.static_context():
            return context
        if not self.sources:
            return ''
        chunks = self._rank(query, self.chunks, include_unmatched=True)
        return self._render_context(self._excerpt(chunk, query, 1800) for chunk in chunks)

    def document_context(self):
        if not self.sources or not all(self.chunks_by_source.values()):
            return ''
        return self._render_context(self.studio_excerpts(''))

    def search_workbench_sources(self, query, source_id=''):
        if not isinstance(query, str) or not query.strip() or len(query) > 500 or not isinstance(source_id, str):
            return {'error': '请提供 1–500 字的查询和有效的来源编号。'}
        if source_id and source_id not in self.source_ids:
            return {'error': '资料不在本轮已选来源中。'}
        chunks = self.chunks_by_source[self.source_ids[source_id]] if source_id else self.chunks
        matches = self._rank(query, chunks)
        return {'chunks': [self._excerpt(chunk, query, SEARCH_EXCERPT_LIMIT, for_tool=True)
                           for chunk in matches[:SEARCH_RESULT_LIMIT]]}

    def studio_excerpts(self, focus):
        """Give each selected source space, sampling throughout longer sources."""
        groups = [[chunk for chunk in group if chunk.content.strip()] for group in self.chunks_by_source.values()]
        if not all(groups):
            raise ValidationError({'source_ids': '所选资料中有资料缺少可用正文。'})
        chunks = [chunk for group in groups for chunk in group]
        if sum(len(chunk.content) for chunk in chunks) <= FULL_TEXT_LIMIT:
            return [self._excerpt(chunk) for chunk in chunks]

        focus_matches = self._rank(focus, chunks) if focus else []
        budget = max(1, FULL_TEXT_LIMIT // len(groups))
        excerpts = []
        for group in groups:
            if sum(len(chunk.content) for chunk in group) <= budget:
                excerpts.extend(self._excerpt(chunk) for chunk in group)
                continue
            count = min(len(group), 8, max(1, budget // 600))
            sample = [chunk for chunk in focus_matches if chunk.source_id == group[0].source_id][:max(1, count // 2)]
            covered = {chunk.pk for chunk in sample}
            remaining = [chunk for chunk in group if chunk.pk not in covered]
            span = count - len(sample)
            sample.extend(remaining[i * (len(remaining) - 1) // max(1, span - 1)] for i in range(span))
            excerpts.extend(self._excerpt(chunk, focus, budget // count)
                            for chunk in sorted(sample, key=lambda chunk: chunk.chunk_index))
        return excerpts

    def read_workbench_source_chunks(self, source_id, start_chunk=0, limit=6, *, locator=None):
        if not isinstance(source_id, str) or source_id not in self.source_ids:
            return {'error': '资料不在本轮已选来源中。'}
        if type(start_chunk) is not int or start_chunk < 0 or type(limit) is not int or not 1 <= limit <= 12:
            return {'error': '起始片段须为非负整数，每次可读取 1–12 个片段。'}
        chunks = self.chunks_by_source[self.source_ids[source_id]]
        if locator is not None:
            chunks = _locate_chunks(chunks, locator) if isinstance(locator, dict) else None
            if chunks is None:
                return {'error': '请提供有效的页码、幻灯片或时间戳范围。'}
        window = [chunk for chunk in chunks if chunk.chunk_index >= start_chunk][:limit + 1]
        return {
            'chunks': [self._excerpt(chunk, for_tool=True) for chunk in window[:limit]],
            'next_chunk': window[-1].chunk_index if len(window) > limit else None,
        }


def inject_workbench_context(messages, executor, query):
    grounding = getattr(executor, 'workbench_grounding', None)
    if grounding is None:
        return
    messages[0]['content'] += '\n\n' + workbench_prompt('grounded_qa.txt')
    for message in messages[1:]:
        if message['role'] == 'assistant':
            # Aliases describe the current selection, so historical markers cannot be reused.
            message['content'] = INLINE_MARKER.sub('', message['content'])
    if context := grounding.context(query):
        messages.append({'role': 'user', 'content': context})


def include_workbench_tools(tools, executor, bot_type):
    if bot_type != 'planner' or getattr(executor, 'workbench_grounding', None) is None:
        return tools
    from ai_engine.tool_permissions import filter_tools
    from ai_engine.tool_permissions import set_permitted_tools

    definitions = filter_tools('planner', executor.institution, WORKBENCH_TOOLS, user=executor.user)
    set_permitted_tools(executor, [*executor._permitted_tool_definitions.values(), *definitions])
    return [*tools, *definitions]


def workbench_citation_metadata(content, executor):
    grounding = getattr(executor, 'workbench_grounding', None)
    if grounding is None:
        return {}
    return {'workbench_citations': extract_workbench_citations(content, grounding.citation_registry)}
