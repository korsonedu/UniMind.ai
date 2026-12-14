"""Read-only, ORM-independent snapshots of the source material used for a build."""

from copy import deepcopy
from dataclasses import dataclass, field
import re
from typing import Any

from .exceptions import InvariantViolationError


FAST_MAX_SOURCES = 2
FAST_MAX_CHUNKS = 30
FAST_MAX_CHARS = 25_000
CITE_KEY_PATTERN = re.compile(r"S[1-9][0-9]*#C(?:0|[1-9][0-9]*)\Z")
VISUAL_PLACEHOLDER = r"\[(扫描页|图片资料) P\.[1-9][0-9]*\]"
# Explicit Unicode whitespace keeps the readability filter identical in Python and the database.
_WHITESPACE = (
    "[\t\n\v\f\r\x1c\x1d\x1e\x1f \x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005"
    "\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000]"
)
NONREADABLE_SOURCE_CONTENT = rf"^{_WHITESPACE}*({VISUAL_PLACEHOLDER}{_WHITESPACE}*)?$"
MISSING_SOURCE_TEXT = '所选资料缺少可读正文。请先识别扫描件或图片中的文字，或更换资料。'


def has_readable_text(chunk):
    return re.fullmatch(NONREADABLE_SOURCE_CONTENT, chunk.content) is None


@dataclass(frozen=True)
class SourceChunkItem:
    cite_key: str
    source_id: str
    source_title: str
    source_type: str
    chunk_index: int
    section_node_id: str
    heading_path: tuple[str, ...]
    locator_label: str
    content: str
    char_count: int
    start_seconds: float | None = None
    end_seconds: float | None = None
    page_number: int | None = None
    slide_number: int | None = None

    def __post_init__(self):
        path = (self.heading_path,) if isinstance(self.heading_path, str) else self.heading_path
        object.__setattr__(self, 'heading_path', tuple(text for part in path if (text := part.strip())))


@dataclass(frozen=True)
class SourceDocumentItem:
    source_id: str
    alias: str
    title: str
    source_type: str
    toc_tree: list[dict[str, Any]] = field(default_factory=list)
    chunks: tuple[SourceChunkItem, ...] = ()
    summary: str = ""

    def to_ref_dict(self):
        return {
            "source_id": self.source_id,
            "alias": self.alias,
            "title": self.title,
            "source_type": self.source_type,
            "toc_tree": deepcopy(self.toc_tree),
            "cite_keys": [chunk.cite_key for chunk in self.chunks],
        }


@dataclass(frozen=True)
class SourceCorpus:
    documents: tuple[SourceDocumentItem, ...] = ()

    def __post_init__(self):
        object.__setattr__(self, "documents", tuple(self.documents))
        source_ids = set()
        aliases = set()
        seen_keys = set()
        for document in self.documents:
            if not document.source_id or document.source_id in source_ids:
                raise InvariantViolationError("source IDs must be nonempty and unique")
            if not re.fullmatch(r"S[1-9][0-9]*", document.alias) or document.alias in aliases:
                raise InvariantViolationError(f"duplicate or invalid source alias: {document.alias}")
            source_ids.add(document.source_id)
            aliases.add(document.alias)
            for chunk in document.chunks:
                expected = f"{document.alias}#C{chunk.chunk_index}"
                if (type(chunk.chunk_index) is not int or chunk.source_id != document.source_id or chunk.cite_key != expected
                        or not CITE_KEY_PATTERN.fullmatch(expected) or expected in seen_keys):
                    raise InvariantViolationError(f"invalid or duplicate source chunk: {chunk.cite_key}")
                if not isinstance(chunk.content, str) or not chunk.content.strip():
                    raise InvariantViolationError(f"{expected}: source chunk has no text")
                if type(chunk.char_count) is not int or chunk.char_count != len(chunk.content):
                    raise InvariantViolationError(f"{expected}: char_count differs from its source text")
                seen_keys.add(expected)

    @property
    def chunks(self):
        return tuple(chunk for document in self.documents for chunk in document.chunks)

    @property
    def chunk_index_map(self):
        return {chunk.cite_key: chunk for chunk in self.chunks}

    @property
    def source_count(self):
        return sum(bool(document.chunks) for document in self.documents)

    @property
    def total_chunks(self):
        return sum(len(document.chunks) for document in self.documents)

    @property
    def total_chars(self):
        return sum(chunk.char_count for chunk in self.chunks)


def build_corpus_from_project_sources(sources):
    """Snapshot an iterable of ProjectSource-like objects and their related chunks."""
    documents = []
    for index, source in enumerate(sources, 1):
        source_id = getattr(source, "pk", None)
        if source_id is None:
            source_id = getattr(source, "id", None)
        if source_id is None:
            raise InvariantViolationError("source must have an ID")
        source_id = str(source_id)
        alias = f"S{index}"
        chunks = getattr(source, "chunks")
        if hasattr(chunks, "all"):
            chunks = chunks.all()
        items = []
        for chunk in sorted(chunks, key=lambda row: row.chunk_index):
            if not has_readable_text(chunk):
                continue
            heading_path = getattr(chunk, "heading_path", None)
            if not heading_path:
                heading_path = getattr(chunk, "heading", "") or ()
            section_id = getattr(chunk, "section_node_id", None)
            items.append(SourceChunkItem(
                cite_key=f"{alias}#C{chunk.chunk_index}",
                source_id=source_id, source_title=source.title, source_type=source.source_type,
                chunk_index=chunk.chunk_index,
                section_node_id=str(chunk.chunk_index if section_id in (None, "") else section_id),
                heading_path=heading_path,
                locator_label=getattr(chunk, "locator_label", "") or f"Chunk {chunk.chunk_index}",
                content=chunk.content, char_count=len(chunk.content),
                start_seconds=getattr(chunk, "start_seconds", None),
                end_seconds=getattr(chunk, "end_seconds", None),
                page_number=getattr(chunk, "page_number", None),
                slide_number=getattr(chunk, "slide_number", None),
            ))
        documents.append(SourceDocumentItem(
            source_id, alias, source.title, source.source_type,
            deepcopy(getattr(source, "toc_tree", None) or []), tuple(items), getattr(source, "summary", "") or "",
        ))
    return SourceCorpus(tuple(documents))


def streaming_source_preview(build):
    """Use bounded text already visible to the build, without invoking an ingester."""
    from .source_alignment import linked_sources

    sources = linked_sources(build)
    if build.requirements.get('graph_revision'):
        from django.db.models import Case, When

        sources = sources.order_by(Case(When(pk=build.primary_source_id, then=0), default=1), '-created_at', 'pk')
    else:
        sources = sources.order_by('created_at', 'pk')
    return source_preview(sources)


def source_preview(sources):
    from django.db.models import Q
    from django.db.models.functions import Substr
    from ai_assistant.models import ProjectSourceChunk

    sources = sources.values(
        'pk', 'title', 'source_type', 'toc_tree',
    )[:3]
    remaining = 2000
    preview = []
    for source in sources:
        item = {'title': source['title'][:120], 'source_type': source['source_type']}
        if remaining:
            titles = _preview_toc(source['toc_tree'], remaining)
            if titles:
                item['toc'] = titles
                remaining -= sum(map(len, titles))
            else:
                chunks = ProjectSourceChunk.objects.filter(source_id=source['pk']).filter(
                    Q(start_seconds__isnull=True) | Q(start_seconds__lt=900, end_seconds__lte=900),
                ).exclude(content__regex=NONREADABLE_SOURCE_CONTENT).order_by('chunk_index')
                pieces = []
                for text in chunks.annotate(preview_text=Substr('content', 1, remaining)).values_list('preview_text', flat=True)[:12]:
                    excerpt = text.strip()[:remaining]
                    if excerpt:
                        pieces.append(excerpt)
                        remaining -= len(excerpt) + (1 if remaining > len(excerpt) else 0)
                    if not remaining:
                        break
                if pieces:
                    item['excerpt'] = '\n'.join(pieces)
        preview.append(item)
    return preview


def _preview_toc(tree, budget):
    """Read real headings in TOC order, skipping placeholder page/timestamp locators."""
    stack = [iter(tree)]
    titles = []
    while stack and len(titles) < 16 and budget:
        node = next(stack[-1], None)
        if node is None:
            stack.pop()
            continue
        title = (node.get('title') or '').strip()[:min(100, budget)]
        if title and title != node.get('locator') and title not in titles:
            titles.append(title)
            budget -= len(title)
        if node.get('children'):
            stack.append(iter(node['children']))
    return titles


def select_build_track(corpus, requested_track="auto"):
    if requested_track not in {"auto", "fast", "full"}:
        raise InvariantViolationError(f"unsupported requested track: {requested_track!r}")
    if corpus is None or not corpus.total_chunks:
        return "ungrounded"
    if requested_track != "auto":
        return requested_track
    if (corpus.source_count <= FAST_MAX_SOURCES and corpus.total_chunks <= FAST_MAX_CHUNKS
            and corpus.total_chars <= FAST_MAX_CHARS):
        return "fast"
    return "full"
