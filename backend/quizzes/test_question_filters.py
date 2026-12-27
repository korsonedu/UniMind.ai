from types import SimpleNamespace
from unittest.mock import patch

from django.http import QueryDict
from django.utils import timezone
from django.test import TestCase, override_settings

from users.models import User
from .models import KnowledgePoint, Question
from .views_question import QuestionListView


@override_settings(UNIMIND_CONTENT_INSTITUTION_ID='global')
class PracticeQuestionFilterTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='practice-filter', role='student')
        self.subject = KnowledgePoint.objects.create(name='金融学', level='sub')
        self.topic = KnowledgePoint.objects.create(name='利率', parent=self.subject)
        self.normal = Question.objects.create(text='基础题', knowledge_point=self.topic)
        self.hard = Question.objects.create(text='困难题', knowledge_point=self.topic, difficulty_level='hard')
        self.other = Question.objects.create(text='其他学科困难题', difficulty_level='hard')

    def queryset(self, query):
        view = QuestionListView()
        view.request = SimpleNamespace(user=self.user, query_params=QueryDict(query))
        return view.get_queryset()

    @patch('quizzes.views_question.build_adaptive_question_ids')
    def test_subject_and_difficulty_filter_before_adaptive_selection(self, scheduler):
        def select(**kwargs):
            self.assertEqual(list(kwargs['base_queryset'].values_list('id', flat=True)), [self.hard.id])
            self.assertEqual(kwargs['preference'], 'review_first')
            return {'question_ids': [self.hard.id], 'meta': {}}

        scheduler.side_effect = select
        result = self.queryset(f'limit=5&sub_ids={self.subject.id}&difficulty_level=hard&preference=review_first')
        self.assertEqual(list(result), [self.hard])

    def test_explicit_drill_ids_preserve_order_and_apply_difficulty(self):
        ids = f'{self.other.id},{self.normal.id},{self.hard.id}'
        self.assertEqual(list(self.queryset(f'ids={ids}')), [self.other, self.normal, self.hard])
        self.assertEqual(list(self.queryset(f'ids={ids}&difficulty_level=hard')), [self.other, self.hard])

    @patch('quizzes.services.memorix_scheduler._build_adjacency_from_edges', return_value={})
    @patch('quizzes.memorix.service.estimate_user_mastery')
    def test_kt_reorders_without_edges_only_with_history(self, estimate, edges):
        from quizzes.services.memorix_scheduler import _field_rerank

        ids = [self.normal.pk, self.hard.pk]
        estimate.return_value = {'history_count': 0, 'knowledge_points': {},
                                 'predictions': {ids[0]: .9, ids[1]: .2}}
        self.assertEqual(_field_rerank(ids, self.user, timezone.now()), ids)
        estimate.return_value['history_count'] = 1
        self.assertEqual(_field_rerank(ids, self.user, timezone.now()), ids[::-1])

    @patch('quizzes.memorix.field._get_redis')
    def test_live_edge_replaces_its_persisted_copy_only(self, redis):
        from quizzes.memorix.field import build_outgoing_adjacency, diffuse_user
        from quizzes.models import KnowledgeEdge

        a, b = [KnowledgePoint.objects.create(name=label).pk for label in ('单利', '复利')]
        KnowledgeEdge.objects.create(source_id=a, target_id=b, source_type='data', edge_type='confusion', weight=.1)
        KnowledgeEdge.objects.create(source_id=a, target_id=b, source_type='data', edge_type='co_occur', weight=.3)
        KnowledgeEdge.objects.create(source_id=a, target_id=b, source_type='manual', edge_type='similar', weight=.2)
        conn = redis.return_value
        conn.scan.return_value = (0, [b'forward', b'reverse'])
        conn.hgetall.side_effect = lambda key: {b'source_id': a if key == b'forward' else b,
            b'target_id': b if key == b'forward' else a, b'weight': b'0.4'}
        self.assertEqual(build_outgoing_adjacency([a]), {a: [(b, .2), (b, .4)]})
        conn.hget.return_value = None
        with patch('quizzes.memorix.field.get_u_vector', return_value={a: .5, b: .25}), \
                patch('quizzes.memorix.field.set_u_vector') as save, \
                patch('quizzes.memorix.field.get_field_params', return_value={'decay': 0., 'beta_e': .1}):
            diffuse_user(self.user.pk)
        self.assertAlmostEqual(save.call_args.args[1][b], .27)
        KnowledgeEdge.objects.filter(source_id=a, target_id=b, source_type='manual').update(is_active=False)
        self.assertFalse(build_outgoing_adjacency([a]).get(a))
        KnowledgeEdge.objects.filter(source_id=a, target_id=b, source_type='manual').update(is_active=True)
        redis.return_value = None
        self.assertCountEqual(build_outgoing_adjacency([a])[a], [(b, .2), (b, .3)])

    @patch('core.redis.get_redis_connection')
    @patch('quizzes.models.ReviewLog.objects.filter')
    def test_learned_weight_preserves_manual_relation(self, logs, redis):
        from quizzes.models import KnowledgeEdge
        from quizzes.tasks import learn_edge_weights_from_reviews

        a, b = [KnowledgePoint.objects.create(name=label).pk for label in ('单利', '复利')]
        pair = dict(source_id=a, target_id=b, edge_type='co_occur')
        KnowledgeEdge.objects.create(**pair, source_type='manual', weight=.2)
        logs.return_value.select_related.return_value.order_by.return_value.only.return_value = [
            SimpleNamespace(user_id=i, knowledge_point_id=kp, grade=grade)
            for i in range(10) for kp, grade in [(a, 4), (b, 4), (b, 1)]]
        redis.return_value.scard.return_value = 3
        learn_edge_weights_from_reviews()
        self.assertCountEqual(KnowledgeEdge.objects.filter(**pair).values_list('source_type', 'weight'),
                              [('manual', .2), ('data', 1.)])

    def test_empty_difficulty_keeps_mixed_questions(self):
        self.assertCountEqual(self.queryset('search=题&difficulty_level='), [self.normal, self.hard, self.other])
