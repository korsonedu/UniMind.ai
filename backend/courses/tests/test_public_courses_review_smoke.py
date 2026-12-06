import pytest


@pytest.mark.django_db
def test_course_entry_does_not_open_articles(auth_client, user, settings):
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    from articles.models import Article
    from users.models import CourseStudentStatus
    article = Article.objects.create(title='restricted article', content='private content')
    assert auth_client.get('/api/articles/').status_code == 404
    assert auth_client.get(f'/api/articles/{article.pk}/').status_code == 403
    assert auth_client.post(f'/api/articles/{article.pk}/view/').status_code == 404
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    assert auth_client.get(f'/api/articles/{article.pk}/').json()['content'] == 'private content'


@pytest.mark.django_db
def test_shared_tag_does_not_expand_private_courses(auth_client, settings):
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    from courses.models import Course, CourseModule, CourseTag, CourseTagRelation
    module = CourseModule.objects.create(subject='finance', name='open', is_public=True)
    public = Course.objects.create(is_published=True, title='open lesson', module=module)
    private = Course.objects.create(is_published=True, title='private lesson')
    tag = CourseTag.objects.create(name='shared', slug='shared')
    for course in (public, private):
        CourseTagRelation.objects.create(course=course, tag=tag)
    tags = auth_client.get('/api/courses/tags/').json()
    tags = tags.get('results', tags) if isinstance(tags, dict) else tags
    assert tags[0]['course_count'] == 1
    assert [course['id'] for course in tags[0]['courses']] == [public.pk]
    nested = auth_client.get(f'/api/courses/{public.pk}/').json()['tags'][0]
    assert nested['course_count'] == 1
    assert [course['id'] for course in nested['courses']] == [public.pk]
