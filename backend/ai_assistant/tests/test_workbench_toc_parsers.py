from io import BytesIO
from unittest.mock import Mock

import pytest
import requests
from django.core.files.uploadedfile import SimpleUploadedFile
from docx import Document
from pypdf import PdfReader, PdfWriter

from ai_assistant.models import ConversationProject, ProjectSource, ProjectSourceChunk
from ai_assistant.services.facts import workbench_parsers as parsers
from ai_assistant.services.facts.workbench_ingest import backfill_source_toc, process_project_source
from ai_assistant.tests.test_workbench_sources_pipeline import _pdf, _pptx
from courses.models import Album, Course, CourseModule, CourseOutline, OutlineItem, VideoTranscript


def _headings(toc):
    return [(node['title'], node['parent_id']) for node in parsers.flatten_toc_nodes(toc)]


def test_markdown_retains_four_heading_levels_and_original_line_numbers():
    chunks = parsers.parse_text_content(
        '# 第一章\n\n## 第二层\n\n### 第三层\n\n#### 第四层\n正文。\n'
        '\x60\x60\x60md\n# 这是代码\n\x60\x60\x60\n\n## 下一节\n结尾。'
    )
    toc = parsers.build_toc_from_chunks(chunks)
    assert _headings(toc) == [
        ('第一章', None), ('第二层', 'text-1'), ('第三层', 'text-2'), ('第四层', 'text-3'), ('下一节', 'text-1'),
    ]
    first, second = chunks[-2:]
    assert first['heading_path'] == '第一章 > 第二层 > 第三层 > 第四层'
    assert first['section_node_id'] == 'text-4'
    assert first['metadata']['line_numbers'] == [7, None, 8, 9, 10, 11]
    assert '# 这是代码' in first['content']
    assert second['heading_path'] == '第一章 > 下一节'


def test_plain_text_and_docx_keep_chinese_heading_hierarchy():
    headings = ['第一章 货币', '第一节 信用', '一、信用分类', '1.1 信用工具']
    text_chunks = parsers.parse_text_content('\n'.join([*headings, '这是信用工具的正文。']))
    document = Document()
    for heading in headings:
        document.add_paragraph(heading)
    document.add_paragraph('这是信用工具的正文。')
    stream = BytesIO()
    document.save(stream)
    docx_chunks = parsers.parse_docx_file(stream)

    for chunks, prefix in ((text_chunks, 'text'), (docx_chunks, 'docx')):
        assert _headings(parsers.build_toc_from_chunks(chunks)) == [
            (heading, f'{prefix}-{index}' if index else None) for index, heading in enumerate(headings)
        ]
        assert chunks[-1]['heading_path'] == ' > '.join(headings)


def test_docx_native_heading_styles_take_precedence():
    document = Document()
    document.add_heading('说明', level=1)
    document.add_heading('第三章 复习题', level=4)
    document.add_paragraph('题目正文。')
    stream = BytesIO()
    document.save(stream)
    chunks = parsers.parse_docx_file(stream)
    assert _headings(parsers.build_toc_from_chunks(chunks)) == [('说明', None), ('第三章 复习题', 'docx-1')]


def test_pdf_bookmark_hierarchy_preserves_pages_and_quotes(monkeypatch, settings):
    monkeypatch.delenv('DOC_PARSER_ENDPOINT', raising=False)
    settings.DOC_PARSER_ENDPOINT = ''
    data = _pdf(['Part one.'], ['Section one.'], ['More section content.'])
    writer = PdfWriter()
    writer.append_pages_from_reader(PdfReader(BytesIO(data)))
    parent = writer.add_outline_item('Part one', 0)
    writer.add_outline_item('Section one', 1, parent=parent)
    stream = BytesIO()
    writer.write(stream)

    chunks, page_count = parsers.parse_pdf_document(stream)
    toc = parsers.build_toc_from_chunks(chunks)
    assert page_count == 3
    assert _headings(toc) == [('Part one', None), ('Section one', 'pdf-outline-1')]
    assert [chunk['page_number'] for chunk in chunks] == [1, 2, 3]
    assert [chunk['heading_path'] for chunk in chunks[1:]] == ['Part one > Section one'] * 2
    assert chunks[2]['metadata']['line_numbers'] == [1]
    assert toc[0]['children'][0]['char_count'] == sum(len(chunk['content']) for chunk in chunks[1:])


def test_pdf_uses_recognized_headings_without_bookmarks(monkeypatch, settings):
    monkeypatch.delenv('DOC_PARSER_ENDPOINT', raising=False)
    settings.DOC_PARSER_ENDPOINT = ''
    chunks = parsers.parse_pdf_bytes(_pdf(['Chapter 1 Money', 'Overview.'], ['Section 1 Credit', 'Details.']))
    assert _headings(parsers.build_toc_from_chunks(chunks)) == [
        ('Chapter 1 Money', None), ('Section 1 Credit', 'pdf-heading-1'),
    ]


def test_pdf_keeps_sibling_bookmarks_on_the_same_page(monkeypatch, settings):
    monkeypatch.delenv('DOC_PARSER_ENDPOINT', raising=False)
    settings.DOC_PARSER_ENDPOINT = ''
    writer = PdfWriter()
    writer.append_pages_from_reader(PdfReader(BytesIO(_pdf(['Content of both sections.']))))
    chapter = writer.add_outline_item('Chapter', 0)
    writer.add_outline_item('First section', 0, parent=chapter)
    writer.add_outline_item('Second section', 0, parent=chapter)
    stream = BytesIO()
    writer.write(stream)
    chunks = parsers.parse_pdf_file(stream)
    toc = parsers.build_toc_from_chunks(chunks)
    assert _headings(toc) == [
        ('Chapter', None), ('First section', 'pdf-outline-1'), ('Second section', 'pdf-outline-1'),
    ]
    assert len(chunks) == 1
    assert chunks[0]['locator_label'] == 'P.1'


def test_optional_pdf_endpoint_returns_structure_and_falls_back(monkeypatch, settings):
    settings.DOC_PARSER_ENDPOINT = 'https://parser.example.test/convert'
    response = Mock()
    response.json.return_value = {'markdown': '# 概述\n## 术语\n可引用段落。'}
    post = Mock(return_value=response)
    monkeypatch.setattr(parsers.requests, 'post', post)
    data = _pdf(['Embedded PDF text.'])
    chunks, page_count = parsers.parse_pdf_document(BytesIO(data))
    assert page_count == 1
    assert chunks[-1]['heading_path'] == '概述 > 术语'
    assert chunks[-1]['content'] == '术语\n\n可引用段落。'
    assert post.call_args.args == (settings.DOC_PARSER_ENDPOINT,)
    assert post.call_args.kwargs['files']['file'][2] == 'application/pdf'

    post.side_effect = requests.Timeout
    assert parsers.parse_pdf_bytes(data)[0]['content'] == 'Embedded PDF text.'


def test_pptx_toc_tracks_legacy_slide_anchors():
    chunks = parsers.parse_pptx_file(BytesIO(_pptx()))
    toc = parsers.build_toc_from_chunks(chunks)
    assert _headings(toc) == [('第一张', None), ('第二张', None)]
    assert [(node['node_id'], node['locator']) for node in toc] == [
        ('slide-1', 'Slide 1'), ('slide-2', 'Slide 2'),
    ]
    assert [chunk['section_node_id'] for chunk in chunks] == ['slide-1', 'slide-2']


@pytest.mark.django_db
def test_standalone_text_and_userless_platform_video_ingest(user):
    text = ProjectSource.objects.create(
        user=user, owner_scope=ProjectSource.OwnerScope.STANDALONE_BUILD, source_type=ProjectSource.Type.TEXT,
        title='讲义', metadata={'text': '# 入门\n## 原理\n原理正文。'},
    )
    ready = process_project_source(text)
    assert ready.status == ProjectSource.Status.READY
    assert ready.chunks.last().heading_path == '入门 > 原理'

    video = ProjectSource.objects.create(
        owner_scope=ProjectSource.OwnerScope.PLATFORM_CORPUS, source_type=ProjectSource.Type.EXTERNAL_VIDEO,
        title='公开课程', source_url='https://www.bilibili.com/video/BVabc/',
        metadata={
            'platform': 'bilibili', 'external_id': 'BVabc',
            'segments': [{'start_time': 15, 'end_time': 21, 'text': '可引用字幕。'}],
        },
    )
    ready = process_project_source(video.pk)
    assert ready.status == ProjectSource.Status.READY
    assert ready.user_id is None
    chunk = ready.chunks.get()
    assert ready.toc_tree[0]['node_id'] == chunk.section_node_id
    assert ready.toc_tree[0]['locator'] == chunk.heading_path == '00:15'


@pytest.mark.django_db
def test_standalone_accepts_legacy_gb18030_upload(user, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    source = ProjectSource.objects.create(
        user=user, owner_scope=ProjectSource.OwnerScope.STANDALONE_BUILD, source_type=ProjectSource.Type.TEXT,
        title='讲义', file=SimpleUploadedFile('讲义.txt', '这份讲义使用旧编码。'.encode('gb18030')),
    )
    ready = process_project_source(source)
    assert ready.status == ProjectSource.Status.READY
    assert ready.chunks.get().content == '这份讲义使用旧编码。'


@pytest.mark.django_db
def test_platform_scope_does_not_bypass_project_owner_check(user):
    project = ConversationProject.objects.create(user=user, name='我的项目')
    source = ProjectSource.objects.create(
        project=project, owner_scope=ProjectSource.OwnerScope.PLATFORM_CORPUS, source_type=ProjectSource.Type.TEXT,
        title='讲义', metadata={'text': '项目内容。'},
    )
    assert process_project_source(source).status == ProjectSource.Status.FAILED
    assert not source.chunks.exists()


@pytest.mark.django_db
def test_backfill_uses_existing_pages_without_reparsing_or_replacing_chunks(user, monkeypatch):
    project = ConversationProject.objects.create(user=user, name='旧项目')
    source = ProjectSource.objects.create(
        project=project, user=user, source_type=ProjectSource.Type.PDF, title='旧讲义',
        status=ProjectSource.Status.READY,
    )
    entries = [
        ProjectSourceChunk.objects.create(
            source=source, anchor_type='page', page_number=3, chunk_index=index, heading='信用',
            locator_label=locator, content='可引用正文。',
        )
        for index, locator in enumerate(('P.3', 'P.3 (2)'))
    ]
    post = Mock(side_effect=AssertionError('旧来源不应重新解析'))
    monkeypatch.setattr(parsers.requests, 'post', post)
    first = backfill_source_toc(source)
    second = backfill_source_toc(source)
    assert first.toc_tree == second.toc_tree
    assert first.toc_tree[0]['node_id'] == 'page-3'
    assert list(source.chunks.values_list('pk', 'section_node_id', 'heading_path')) == [
        (entry.pk, 'page-3', '信用') for entry in entries
    ]
    post.assert_not_called()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ('kind', 'url', 'outline', 'locators'),
    [
        ('bilibili_series', 'https://www.bilibili.com/video/BVabc/', 'P1 导言\nP2 例题', ['P1', 'P2']),
        ('web_repo', 'https://github.com/example/course', '导言 https://example.test/lectures/#intro', ['#intro']),
    ],
)
def test_public_custom_outlines_create_clickable_sections(user, monkeypatch, kind, url, outline, locators):
    fetch = Mock(side_effect=AssertionError('自定义目录不应访问网页'))
    monkeypatch.setattr(parsers.learning_resources, 'public_text', fetch)
    source = ProjectSource.objects.create(
        user=user, owner_scope=ProjectSource.OwnerScope.STANDALONE_BUILD, source_type=kind, title='系列资料',
        source_url=url, metadata={'outline_text': outline},
    )
    ready = process_project_source(source)
    assert ready.status == ProjectSource.Status.READY
    assert [node['locator'] for node in ready.toc_tree] == locators
    assert [node['node_id'] for node in ready.toc_tree] == list(ready.chunks.values_list('section_node_id', flat=True))
    assert all(node['url'].startswith('https://') for node in ready.toc_tree)
    fetch.assert_not_called()


def test_public_repo_directory_resolves_relative_document_links(monkeypatch):
    url = 'https://github.com/example/course'
    monkeypatch.setattr(parsers.learning_resources, 'public_text', lambda url: (
        url, '<h1>公开讲义</h1><a href="notes/one.md">第一讲</a><a href="notes/two.md">第二讲</a>',
    ))
    chunks, resolved_url, title = parsers.parse_public_outline(url, kind='web_repo')
    toc = parsers.build_toc_from_chunks(chunks, url=resolved_url)
    assert title == '公开讲义'
    assert [node['url'] for node in toc] == [f'{url}/blob/HEAD/notes/{name}.md' for name in ('one', 'two')]


def test_bilibili_multipart_uses_resolved_video_title_and_pages(monkeypatch):
    url = 'https://www.bilibili.com/video/BVabc'
    monkeypatch.setattr(parsers.learning_resources, 'public_text', lambda url: (
        url, '<script>__INITIAL_STATE__={"videoData":{"title":"合集","pages":'
        '[{"page":1,"part":"导言"},{"page":2,"part":"练习"}]}};</script>',
    ))
    chunks, resolved_url, title = parsers.parse_public_outline(url, kind='bilibili_series')
    toc = parsers.build_toc_from_chunks(chunks, url=resolved_url)
    assert title == '合集'
    assert [(node['title'], node['url']) for node in toc] == [('导言', f'{url}?p=1'), ('练习', f'{url}?p=2')]


@pytest.mark.django_db
@pytest.mark.parametrize('source_type', [ProjectSource.Type.COURSE_ALBUM, ProjectSource.Type.COURSE])
def test_platform_course_sources_keep_gated_content_private(user, settings, source_type):
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    album = Album.objects.create(name='公开专辑')
    module = CourseModule.objects.create(name='公开模块', is_public=True)
    public = Course.objects.create(
        title='公开课', album_obj=album, module=module, is_published=True, description='公开课程简介。',
    )
    Course.objects.create(title='未发布', album_obj=album, module=module)
    Course.objects.create(title='非公开模块', album_obj=album, is_published=True)
    outline = CourseOutline.objects.create(course=public, status='completed')
    OutlineItem.objects.create(outline=outline, title='会员大纲', timestamp=0, index=0)
    VideoTranscript.objects.create(course=public, asr_status='completed', full_text='会员课程字幕。')
    source = ProjectSource.objects.create(
        user=user, owner_scope=ProjectSource.OwnerScope.PLATFORM_CORPUS, source_type=source_type,
        title=public.title, course=public, metadata={'album_id': album.pk},
    )
    ready = process_project_source(source)
    assert ready.status == ProjectSource.Status.READY
    expected_title = album.name if source_type == ProjectSource.Type.COURSE_ALBUM else public.title
    assert ready.title == expected_title
    assert [node['url'] for node in ready.toc_tree] == [f'/course/{public.pk}']
    content = ready.chunks.get().content
    assert '公开课程简介。' in content
    assert '会员大纲' not in content
    assert '会员课程字幕' not in content
