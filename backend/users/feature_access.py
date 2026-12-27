"""Student feature access, independent of curriculum labels and service quotas."""
from .learning import LEARNING_FEATURES

FEATURE_AREAS = [
    {'key': 'ai.assistant', 'name': '小宇'},
    {'key': 'full.report', 'name': '小宇学习上下文'},
    {'key': 'course.video', 'name': '课程中心'},
    {'key': 'quiz.exam', 'name': '习题训练'},
]
FEATURE_PARENTS = {'video.outline': 'course.video', 'wrong.review': 'quiz.exam',
                   'memorix.review': 'quiz.exam', 'quiz.manual': 'quiz.exam'}


def learning_features(user):
    if not user or not user.is_authenticated or not user.is_active:
        return []
    from .permissions import get_user_capabilities
    capabilities = get_user_capabilities(user)
    features = [key for key in LEARNING_FEATURES if key in capabilities]
    return [key for key in features if FEATURE_PARENTS.get(key, key) in features]


def has_learning_feature(user, feature):
    return feature in learning_features(user)


def can_use_learning_context(user):
    return has_learning_feature(user, 'full.report')


def request_feature(request):
    path = request.path
    for prefix, feature in (
        ('/api/courses/', 'course.video'),
        ('/api/users/me/diagnostic/', 'quiz.exam'),
        ('/api/ai/dashboard/', 'full.report'), ('/api/ai/memory/', 'full.report'),
        ('/api/ai/practice/', 'quiz.exam'), ('/api/ai/grading/', 'quiz.exam'),
        ('/api/articles/', 'course.video'),
        ('/api/users/me/checkin/', 'full.report'),
    ):
        if path.startswith(prefix):
            return feature
    if path.startswith('/api/ai/'):
        return 'ai.assistant'
    if path.startswith('/api/quizzes/') and not path.startswith('/api/quizzes/admin/'):
        return 'quiz.exam'
    return None
