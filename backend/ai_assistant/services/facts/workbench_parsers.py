"""Deterministic text extraction with locators suitable for citations."""

import http.client
import logging
import os
import re
from contextlib import ExitStack
from html import unescape
from html.parser import HTMLParser
from io import BytesIO
from urllib.parse import urlsplit

import requests
from django.conf import settings
from docx import Document
from docx.text.paragraph import Paragraph
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pypdf import PdfReader
from pypdf.errors import PyPdfError
from pypdfium2 import PdfiumError
from rest_framework.exceptions import ValidationError

from ai_assistant.services.runtime import learning_resources

from .workbench_pdf_render import open_pdf, pdf_page_has_visual_content


class WorkbenchParseError(ValueError):
    """An extraction failure with a message suitable for the source owner."""


PDF_NO_TEXT = '该 PDF 未检测到可提取文本层（可能为纯扫描件或受密码保护）'
MARKDOWN_HEADING = re.compile(r'^ {0,3}(#{1,4})[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$')
MARKDOWN_FENCE = re.compile(r'^ {0,3}(`{3,}|~{3,})(.*)$')


PLAIN_HEADING = re.compile(
    r'^(?:'
    r'(?P<chapter>第\s*[一二三四五六七八九十百千0-9]+\s*(?:[篇部章]|单元)|(?:Chapter|Part|Unit|Module)\s+\d+\b)'
    r'|(?P<section>第\s*[一二三四五六七八九十百千0-9]+\s*[节讲课]|Section\s+\d+\b)'
    r'|(?P<enumerated>[一二三四五六七八九十]+[、.．])'
    r'|(?P<number>\d+(?:[.．]\d+){1,3})(?=\s|[、.．\u3400-\u9fff]|$)'
    r')',
    re.I,
)
logger = logging.getLogger(__name__)


def clean_resource_excerpt(text: str, max_len: int = 600) -> str:
    """Clean Markdown and HTML fragments for readable source excerpts."""
    value = unescape(text or '')
    value = re.sub(r'<(script|style)\b[^>]*>.*?</\1\s*>', ' ', value, flags=re.I | re.S)
    value = re.sub(r'<[^>]+>', ' ', value)
    value = re.sub(r'!?\[([^\]]*)\]\([^)]*\)', r'\1', value)
    value = re.sub(r'\x60{3}[\s\S]*?\x60{3}|~{3}[\s\S]*?~{3}', ' ', value)
    value = re.sub(r'\x60([^\x60]+)\x60', r'\1', value)
    value = re.sub(r'[*_~]+', '', value)
    value = re.sub(r'(?:^|\s)[#>*\x60]{1,4}(?=\s|$)|\bhttps?://\S+', ' ', value)
    cleaned = ' '.join(value.split())
    if max_len and len(cleaned) > max_len:
        return cleaned[:max_len - 1].rstrip() + '…'
    return cleaned


def flatten_toc_nodes(toc_tree: list[dict]) -> list[dict]:
    """Return PageIndex node fields in pre-order, without their child lists."""
    flattened = []
    for node in toc_tree:
        flattened.append({key: value for key, value in node.items() if key != 'children'})
        flattened.extend(flatten_toc_nodes(node['children']))
    return flattened


def _section(node_id, title, locator, url=''):
    return {'node_id': node_id, 'title': title, 'locator': locator, 'url': url}


def _set_section(chunk, path):
    chunk['section_node_id'] = path[-1]['node_id']
    chunk['heading_path'] = ' > '.join(section['title'] for section in path)[:500]


def build_toc_from_chunks(chunks: list[dict], *, title: str = '', url: str = '') -> list[dict]:
    """Build a PageIndex tree; fill section_node_id and heading_path on the input chunks."""
    roots = []
    nodes = {}
    previous_heading = previous_section = None

    def ensure_path(path):
        parent = None
        for section in path:
            node_id = section['node_id']
            if node_id not in nodes:
                node = {
                    **section,
                    'parent_id': parent['node_id'] if parent else None,
                    'title': clean_resource_excerpt(section['title'], 160) or node_id,
                    'url': section['url'] or url,
                    'summary': '',
                    'char_count': 0,
                    'children': [],
                }
                (parent['children'] if parent else roots).append(node)
                nodes[node_id] = node
            parent = nodes[node_id]
        return parent

    for index, chunk in enumerate(chunks, 1):
        anchor = chunk['anchor_type']
        heading = chunk.get('heading') or ''
        metadata = chunk.get('metadata') or {}
        path = metadata.get('section_path')
        if not path:
            locator = chunk['locator_label']
            page, slide = chunk.get('page_number'), chunk.get('slide_number')
            if anchor == 'page' and page is not None:
                node_id = f'page-{page}'
            elif anchor == 'slide' and slide is not None:
                node_id = f'slide-{slide}'
            elif anchor == 'section' and heading and heading == previous_heading:
                node_id = previous_section
            else:
                node_id = f'chunk-{index}'
            path = [_section(node_id, heading or locator or title, locator, metadata.get('url', ''))]
        previous_heading = heading if anchor == 'section' else None
        previous_section = path[-1]['node_id']
        _set_section(chunk, path)
        for outline_path in metadata.get('outline_paths', ()):
            ensure_path(outline_path)
        node = ensure_path(path)
        node['char_count'] += len(chunk['content'])
        if not node['summary']:
            node['summary'] = clean_resource_excerpt(chunk['content'], 120)
    for node in nodes.values():
        if not node['summary']:
            node['summary'] = node['title']
    return roots


def _plain_heading_level(text):
    if len(text) > 120 or text.endswith(('。', '；', ';', '.', '，', ',')):
        return 0
    match = PLAIN_HEADING.match(text)
    if not match:
        return 0
    if match.lastgroup == 'number':
        return len(re.split(r'[.．]', match['number'])) + 2
    return {'chapter': 1, 'section': 2, 'enumerated': 3}[match.lastgroup]


def _push_section(stack, level, section):
    while stack and stack[-1][0] >= level:
        stack.pop()
    stack.append((level, section))
    return [item for _, item in stack]


def _split_text(text, limit, next_limit=None):
    text = text.strip()
    while len(text) > limit:
        floor = limit // 2
        cut = max(text.rfind(mark, floor, limit) for mark in '\n。！？；.!?; ')
        cut = cut + 1 if cut >= floor else limit
        yield text[:cut].strip()
        text = text[cut:].lstrip()
        limit = next_limit or limit
    if text:
        yield text


def _chunk(anchor_type, locator_label, content, heading='', **anchor):
    return {
        'anchor_type': anchor_type, 'locator_label': locator_label,
        'heading': heading[:240], 'content': content, **anchor,
    }


def _annotate(chunk, path):
    chunk.setdefault('metadata', {})['section_path'] = path
    _set_section(chunk, path)
    return chunk


def parse_pdf_bytes(data):
    return parse_pdf_file(BytesIO(data))


def parse_pdf_file(file):
    return parse_pdf_document(file)[0]


def _pdf_endpoint_chunks(file, endpoint):
    file.seek(0)
    try:
        response = requests.post(endpoint, files={'file': ('document.pdf', file, 'application/pdf')}, timeout=30)
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise WorkbenchParseError('文档解析服务返回了无效结果。')
        content = payload.get('markdown') or payload.get('text')
        if not isinstance(content, str):
            raise WorkbenchParseError('文档解析服务没有返回可读文本。')
        return _section_chunks(_markdown_blocks(content), prefix='pdf-text')
    except (requests.RequestException, WorkbenchParseError):
        logger.warning('Document parser endpoint failed; using the local PDF text layer.')
        return None


def _pdf_outline(reader):
    bookmarks = []

    def visit(items, parents):
        path = parents
        for item in items:
            if isinstance(item, list):
                visit(item, path)
                continue
            number = reader.get_destination_page_number(item)
            if number is None or number < 0:
                path = parents
                continue
            page_number = number + 1
            section = _section(f'pdf-outline-{len(bookmarks) + 1}', item.title, f'P.{page_number}')
            path = [*parents, section]
            bookmarks.append((page_number, path))

    visit(reader.outline, [])
    return sorted(bookmarks, key=lambda mark: mark[0])


def parse_pdf_document(file, *, preserve_page_anchors=False):
    """Return readable chunks and the page count, including blank pages."""
    try:
        reader = PdfReader(file)
        if reader.is_encrypted:
            raise WorkbenchParseError(PDF_NO_TEXT)
        page_count = len(reader.pages)
        endpoint = (getattr(settings, 'DOC_PARSER_ENDPOINT', None) or os.getenv('DOC_PARSER_ENDPOINT', '')).strip()
        if not preserve_page_anchors and endpoint and (chunks := _pdf_endpoint_chunks(file, endpoint)):
            return chunks, page_count

        chunks = []
        try:
            bookmarks = iter(_pdf_outline(reader))
        except PyPdfError:
            bookmarks = iter(())
        next_bookmark = next(bookmarks, None)
        outline_path = []
        pending_paths = []
        stack = []
        with ExitStack() as resources:
            document = None
            for page_number, page in enumerate(reader.pages, 1):
                while next_bookmark and next_bookmark[0] <= page_number:
                    _, outline_path = next_bookmark
                    pending_paths.append(outline_path)
                    next_bookmark = next(bookmarks, None)
                content = (page.extract_text() or '').strip()
                scan = {}
                if preserve_page_anchors and len(content) < 30:
                    has_visual = bool(page.images)
                    if not has_visual:
                        if document is None:
                            document = resources.enter_context(open_pdf(file))
                        has_visual = pdf_page_has_visual_content(document, page_number)
                    if has_visual:
                        scan = {'is_scanned': True, 'needs_vision': True}
                if not content and not scan:
                    continue
                first_line = content.splitlines()[0].strip() if content else ''
                heading = first_line if len(first_line) <= 100 else ''
                locator = f'P.{page_number}'
                level = _plain_heading_level(first_line)
                if outline_path:
                    path = outline_path
                elif level:
                    path = _push_section(stack, level, _section(f'pdf-heading-{page_number}', first_line, locator))
                elif stack:
                    path = [item for _, item in stack]
                else:
                    path = [_section(f'page-{page_number}', heading or locator, locator)]
                offset = 0
                pieces = _split_text(content, 1800) if content else (f'[扫描页 {locator}]',)
                for part, piece in enumerate(pieces, 1):
                    label = locator if part == 1 else f'{locator} ({part})'
                    metadata = dict(scan)
                    if content:
                        offset = content.index(piece, offset)
                        first = content.count('\n', 0, offset) + 1
                        metadata['line_numbers'] = list(range(first, first + piece.count('\n') + 1))
                        offset += len(piece)
                    if pending_paths:
                        metadata['outline_paths'] = pending_paths
                        pending_paths = []
                    chunks.append(_annotate(
                        _chunk('page', label, piece, heading, page_number=page_number,
                               metadata=metadata),
                        path,
                    ))
    except (PyPdfError, PdfiumError) as exc:
        raise WorkbenchParseError('无法读取该 PDF，请检查文件是否完整后重新上传。') from exc

    if not chunks:
        raise WorkbenchParseError(PDF_NO_TEXT)
    if pending_paths:
        metadata = chunks[-1]['metadata']
        metadata.setdefault('outline_paths', []).extend([metadata['section_path'], *pending_paths])
    return chunks, page_count


def _slide_text(shapes):
    for shape in shapes:
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from _slide_text(shape.shapes)
        if shape.has_text_frame:
            yield shape.text
        if shape.has_table:
            for row in shape.table.rows:
                yield ' | '.join(cell.text.strip() for cell in row.cells).strip(' |')


def parse_pptx_file(file):
    return parse_pptx_document(file)[0]


def parse_pptx_document(file):
    """Return readable chunks and the original deck's slide count."""
    chunks = []
    slides = Presentation(file).slides
    for index, slide in enumerate(slides, 1):
        title = slide.shapes.title
        blocks = [text.strip() for text in _slide_text(slide.shapes) if text.strip()]
        if slide.has_notes_slide:
            frame = slide.notes_slide.notes_text_frame
            if frame is not None and frame.text.strip():
                blocks.append(f'[讲者备注] {frame.text.strip()}')
        if blocks:
            heading = title.text.strip() if title is not None else ''
            locator = f'Slide {index}'
            chunk = _chunk('slide', locator, '\n'.join(blocks), heading, slide_number=index)
            _set_section(chunk, [_section(f'slide-{index}', heading or locator, locator)])
            chunks.append(chunk)
    if not chunks:
        raise WorkbenchParseError('该演示文稿没有可提取的幻灯片文本。')
    return chunks, len(slides)


def _section_chunks(blocks, *, prefix):
    """Group consecutive paragraphs under their heading with a 1,400-character cap."""
    chunks = []
    heading = ''
    paragraphs = []
    line_numbers = []
    length = 0
    stack = []
    path = []
    section_index = 0

    def flush():
        nonlocal length
        if not paragraphs:
            return
        index = len(chunks) + 1
        label = f'§{index} {heading[:24]}' if heading else f'第 {index} 节'
        anchor = {'metadata': {'line_numbers': line_numbers.copy()}} if line_numbers else {}
        chunk = _chunk('section', label, '\n\n'.join(paragraphs), heading, **anchor)
        if path:
            _annotate(chunk, path)
        else:
            _set_section(chunk, [_section(f'chunk-{index}', label, label)])
        chunks.append(chunk)
        paragraphs.clear()
        line_numbers.clear()
        length = 0

    for level, text, *source_line in blocks:
        first_line = source_line[0] + text[:len(text) - len(text.lstrip())].count('\n') if source_line else None
        text = text.strip()
        if not text:
            continue
        if level:
            flush()
            heading = text
            section_index += 1
            locator = f'§{len(chunks) + 1} {heading[:24]}'
            path = _push_section(stack, level, _section(f'{prefix}-{section_index}', heading[:240], locator))
        separator = 2 if paragraphs else 0
        if length >= 600 and length + separator + len(text) > 1400:
            flush()
            separator = 0
        offset = 0
        for part, piece in enumerate(_split_text(text, 1400 - length - separator, next_limit=1400)):
            if part:
                flush()
                separator = 0
            if first_line is not None:
                offset = text.index(piece, offset)
                start_line = first_line + text.count('\n', 0, offset)
                if paragraphs:
                    line_numbers.append(None)
                line_numbers.extend(range(start_line, start_line + piece.count('\n') + 1))
                offset += len(piece)
            paragraphs.append(piece)
            length += separator + len(piece)
    flush()
    if not chunks:
        raise WorkbenchParseError('来源没有可提取的正文，请检查内容后重试。')
    return chunks


def _document_blocks(document):
    for item in document.iter_inner_content():
        if isinstance(item, Paragraph):
            style = item.style.style_id
            heading = re.fullmatch(r'Heading([1-9])', style)
            native_level = int(heading[1]) if heading else _plain_heading_level(item.text.strip())
            yield -1 if style == 'Title' else native_level, item.text
        else:
            for row in item.rows:
                yield 0, ' | '.join(cell.text.strip() for cell in row.cells).strip(' |')


def parse_docx_file(file):
    return _section_chunks(_document_blocks(Document(file)), prefix='docx')


def _markdown_blocks(content):
    paragraph = []
    fence = ''
    content = content.replace('\r\n', '\n').replace('\r', '\n')
    first_line = 1
    for number, line in enumerate(content.split('\n'), 1):
        if not paragraph:
            first_line = number
        marker = MARKDOWN_FENCE.match(line)
        if fence:
            paragraph.append(line)
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = ''
            continue
        if marker:
            fence = marker[1]
            paragraph.append(line)
            continue
        heading = MARKDOWN_HEADING.match(line)
        plain_level = _plain_heading_level(line.strip()) if not line.startswith(('    ', '\t')) else 0
        if heading or plain_level or not line.strip():
            if paragraph:
                yield 0, '\n'.join(paragraph), first_line
                paragraph.clear()
            if heading:
                yield len(heading[1]), heading[2], number
            elif plain_level:
                yield plain_level, line, number
        else:
            paragraph.append(line)
    if paragraph:
        yield 0, '\n'.join(paragraph), first_line


def parse_text_content(content):
    return _section_chunks(_markdown_blocks(content.lstrip('\ufeff')), prefix='text')


class _StructuredPage(HTMLParser):
    headings = {'h1', 'h2', 'h3', 'h4'}
    block_tags = headings | {'p', 'li'}
    hidden_tags = {'script', 'style', 'nav', 'noscript', 'footer', 'template'}

    def __init__(self):
        super().__init__()
        self.hidden = 0
        self.in_title = False
        self.title = []
        self.blocks = []
        self.open_blocks = []
        self.parts = []
        self.unstructured = []

    def _flush(self):
        text = ' '.join(''.join(self.parts).split())
        if text:
            tag = self.open_blocks[-1]
            self.blocks.append((int(tag[1]) if tag in self.headings else 0, text))
        self.parts.clear()

    def handle_starttag(self, tag, attrs):
        if tag in self.hidden_tags:
            self.hidden += 1
        if self.hidden:
            return
        if tag == 'title':
            self.in_title = True
        elif tag in self.block_tags:
            self._flush()
            self.open_blocks.append(tag)
        elif tag == 'br' and self.open_blocks:
            self.parts.append(' ')

    def handle_endtag(self, tag):
        if tag in self.hidden_tags:
            self.hidden = max(0, self.hidden - 1)
        if tag == 'title':
            self.in_title = False
        elif not self.hidden and tag in self.open_blocks:
            self._flush()
            while self.open_blocks.pop() != tag:
                pass

    def handle_data(self, data):
        if self.hidden:
            return
        if self.in_title:
            self.title.append(data)
        elif self.open_blocks:
            self.parts.append(data)
        elif data.strip():
            self.unstructured.append(data.strip())

    def close(self):
        super().close()
        self._flush()


def parse_web_url(url):
    """Return citation chunks, the fetched URL after redirects, and the page title."""
    try:
        resolved_url, html = learning_resources.public_text(url)
    except ValidationError as exc:
        raise WorkbenchParseError(str(exc.detail[0])) from exc
    except (OSError, http.client.HTTPException, ValueError) as exc:
        raise WorkbenchParseError('暂时无法读取网页，请检查公开 HTTPS 链接后重试。') from exc

    page = _StructuredPage()
    page.feed(html)
    page.close()
    title = ' '.join(''.join(page.title).split())
    if not title:
        title = next((text for is_heading, text in page.blocks if is_heading), resolved_url)
    chunks = _section_chunks(page.blocks, prefix='web') if page.blocks else parse_text_content('\n'.join(page.unstructured))
    return chunks, resolved_url, title[:240]


def parse_public_outline(url, *, kind, title='', outline_text=''):
    """Resolve a public repository or Bilibili outline into section chunks."""
    from knowledge_builder import public_asset_resolvers

    try:
        parts = urlsplit(url)
        if (len(url) > 3000 or parts.scheme != 'https' or not parts.hostname or
                parts.username is not None or parts.password is not None or parts.port not in (None, 443)):
            raise ValueError
        bilibili = kind == 'bilibili_series'
        if bilibili and public_asset_resolvers.detect_source_kind(url) != 'bilibili':
            raise WorkbenchParseError('请输入有效的 B 站视频或合集链接。')
        if not public_asset_resolvers.is_asset_url_allowed(url, 'intl'):
            raise WorkbenchParseError('不支持该站点，请使用专业开源讲义、Wiki 或公开教材链接。')
        if not isinstance(outline_text, str):
            raise WorkbenchParseError('自定义目录须为文本。')
        segments = public_asset_resolvers.parse_custom_outline_segments(url, outline_text) if outline_text else []
        if not segments:
            result = public_asset_resolvers.resolve_public_asset_url(url, html_fetcher=learning_resources.public_text)
            if bilibili and result['source_kind'] != 'bilibili':
                raise WorkbenchParseError('该链接没有跳转到有效的 B 站视频。')
            url = result['url']
            title = title or result['title']
            segments = result['segments'] or [{
                'title': title, 'url': url, 'locator': result['locator'] or ('P1' if bilibili else '主文档'),
                'summary': result['description'],
            }]
    except WorkbenchParseError:
        raise
    except (ValidationError, OSError, http.client.HTTPException, ValueError, TypeError) as exc:
        message = 'B 站合集解析失败，可粘贴自定义分 P 目录重试。' if kind == 'bilibili_series' else '公开讲义解析失败，请检查链接或自定义目录。'
        raise WorkbenchParseError(message) from exc

    title = title or ('B 站系列合集' if bilibili else '开源讲义资料')
    chunks = []
    for index, segment in enumerate(segments[:120], 1):
        locator = segment['locator'][:80]
        heading = segment['title'][:240]
        content = segment['summary'] or heading
        path = [_section(f'{kind}-{index}', heading, locator, segment['url'])]
        chunks.append(_annotate(_chunk('section', locator, content, heading), path))
    return chunks, url, title[:240]
