import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from ai_assistant.models import ConversationProject, ProjectLearning, ProjectLearningTask
from notes.models import Note, Tag
from quizzes.models import KnowledgePoint, Question, UserKnowledgeState, UserQuestionStatus
from users.learning import set_course_student_status


@pytest.mark.django_db
def test_read_tools_respect_grant_scope_and_learner_ownership(settings, user, auth_client, django_user_model):
    settings.UNIMIND_LEARNING_MEMORY_CONNECTORS = True
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    set_course_student_status(user, True)
    other = django_user_model.objects.create_user(username='other-learner')
    project = ConversationProject.objects.create(user=user, name='现金流')
    ProjectLearning.objects.create(project=project, status='active', current_stage='basics',
                                  plan={'goal': '掌握折现', 'stages': [{'id': 'basics', 'task': '求现值'}]})
    task = ProjectLearningTask.objects.create(project=project, stage_id='basics', title='折现练习',
                                              mode='apply', question_ids=[], question_snapshot={})
    unplanned = ConversationProject.objects.create(user=user, name='未计划')
    other_project = ConversationProject.objects.create(user=other, name='私有项目')
    note = Note.objects.create(user=user, title='折现', content='## 公式\nPV = FV / (1 + r)')
    note.tags.add(Tag.objects.create(user=user, name='复习'))
    other_note = Note.objects.create(user=other, title='折现', content='私有笔记')
    other_note.tags.add(Tag.objects.create(user=other, name='复习'))
    deleted = Note.objects.create(user=user, title='折现', deleted_at=timezone.now())
    deleted.tags.add(*note.tags.all())
    for owner, subject, topic, score in (
        (user, '金融', '折现', 70),
        (user, '金融', '利率', 85),
        (user, '数学', '折现', 90),
        (other, '金融', '折现外部', 30),
    ):
        point = KnowledgePoint.objects.create(subject=subject, name=topic)
        UserKnowledgeState.objects.create(user=owner, knowledge_point=point, mastery_score=score)
        question = Question.objects.create(text='求现值', knowledge_point=point)
        UserQuestionStatus.objects.create(user=owner, question=question, wrong_count=1)

    def grant(prefix='', **options):
        response = auth_client.post(f'/api/ai/{prefix}learning-memory/grants/', {
            'name': 'Agent', **options,
        }, format='json')
        assert response.status_code == 201
        return response.data['token']

    writer = grant(can_write=True, share_notes=True)
    reader = grant()
    note_reader = grant(share_notes=True)
    scoped = grant(f'projects/{project.pk}/', can_write=True, share_notes=True)
    client = APIClient()

    def rpc(token, method, **params):
        response = client.post('/api/ai/learning-memory/mcp/', {
            'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params,
        }, format='json', HTTP_AUTHORIZATION=f'Bearer {token}')
        assert response.status_code == 200
        return response.json()

    def tools(token):
        return {tool['name']: tool for tool in rpc(token, 'tools/list')['result']['tools']}

    def call(token, name, **arguments):
        return rpc(token, 'tools/call', name=name, arguments=arguments)

    project_args = {
        'list_learning_projects': {},
        'get_learning_plan': {'project_id': project.pk},
        'get_knowledge_mastery': {'subject': '金融', 'topic': '折现'},
    }
    note_args = {
        'search_learning_notes': {'keyword': '折现', 'tag': '复习'},
        'read_learning_note': {'note_id': note.pk},
    }
    writer_tools = tools(writer)
    scoped_tools = tools(scoped)
    reader_tools = tools(reader)
    assert len(writer_tools) == 11
    for name, args in (project_args | note_args).items():
        assert writer_tools[name]['annotations']['readOnlyHint']
        assert name not in scoped_tools
        assert 'error' in call(scoped, name, **args)
    for name, args in note_args.items():
        assert name not in reader_tools
        assert 'error' in call(reader, name, **args)

    def read(token, name, **arguments):
        return call(token, name, **arguments)['result']['structuredContent']

    listed = read(reader, 'list_learning_projects')['projects']
    assert {row['id']: row['status'] for row in listed} == {project.pk: 'active', unplanned.pk: 'unplanned'}
    assert all(row['updated_at'] for row in listed)
    plan = read(reader, 'get_learning_plan', **project_args['get_learning_plan'])
    assert plan['plan']['stages'][0]['task'] == '求现值'
    assert [row['id'] for row in plan['tasks']] == [str(task.pk)]
    assert plan['progress'] == {'current_stage': 'basics', 'completed_tasks': 0, 'total_tasks': 1}
    assert 'error' in call(reader, 'get_learning_plan', project_id=other_project.pk)
    assert read(reader, 'get_learning_plan', project_id=unplanned.pk)['plan'] == {}
    assert not ProjectLearning.objects.filter(project=unplanned).exists()
    mastery = read(reader, 'get_knowledge_mastery', **project_args['get_knowledge_mastery'])
    assert mastery['mastery']['avg_mastery'] == 70
    assert [point['kp_name'] for point in mastery['mastery_map']['金融']] == ['折现']
    assert [point['kp_name'] for point in mastery['weak_points']] == ['折现']
    assert [row['note_id'] for row in read(note_reader, 'search_learning_notes', **note_args['search_learning_notes'])['notes']] == [note.pk]
    detail = read(note_reader, 'read_learning_note', note_id=note.pk)
    assert detail['markdown'] == note.content
    assert detail['tags'] == ['复习']
    for hidden in (other_note, deleted):
        assert 'error' in call(note_reader, 'read_learning_note', note_id=hidden.pk)
