from django.test import TestCase

# Create your tests here.


class AlbumListIsolationTests(TestCase):
    """课程学员的专辑列表限定在科晟内容范围。"""

    def setUp(self):
        from django.contrib.auth import get_user_model

        from courses.models import Album, Course
        from users.models import Institution

        User = get_user_model()
        self.inst_a = Institution.objects.create(
            name='机构A', slug='inst-a', contact_name='A', contact_email='a@example.com',
        )
        self.inst_b = Institution.objects.create(
            name='机构B', slug='inst-b', contact_name='B', contact_email='b@example.com',
        )
        self.enterContext(self.settings(UNIMIND_CONTENT_INSTITUTION_ID=str(self.inst_a.pk)))
        self.user_a = User.objects.create_user(
            username='user_a', email='ua@example.com', password='pw', institution=self.inst_b, is_member=True,
        )
        self.global_album = Album.objects.create(name='全局专辑')
        self.album_a = Album.objects.create(name='A机构专辑', institution=self.inst_a)
        self.album_b = Album.objects.create(name='B机构专辑', institution=self.inst_b)
        for album in (self.global_album, self.album_a, self.album_b):
            Course.objects.create(is_published=True, title=album.name, album_obj=album, institution=album.institution)

    def _client(self, user):
        from rest_framework.test import APIClient

        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def test_historical_institution_does_not_change_canonical_album_scope(self):
        resp = self._client(self.user_a).get('/api/courses/albums/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual({a['name'] for a in resp.data}, {'A机构专辑'})


class RetiredCourseManagementTests(TestCase):
    def test_legacy_mutation_routes_are_not_registered(self):
        from django.urls import is_valid_path

        for path in (
            'oss/multipart/init/', 'oss/multipart/complete/', 'oss/multipart/resign/', 'oss/multipart/abort/',
            'modules/assign/', 'tags/batch-assign/', 'tags/1/', 'reorder/', 'learning-goal/',
        ):
            self.assertFalse(is_valid_path('/api/courses/' + path), path)


class CourseSortOrderTests(TestCase):
    """新课程应追加到列表末尾（sort_order 默认 0 会让新课插到最前）。"""

    def setUp(self):
        from django.contrib.auth import get_user_model

        from users.models import Institution

        User = get_user_model()
        self.inst = Institution.objects.create(
            name='机构A', slug='sort-a', contact_name='A', contact_email='a@example.com',
        )
        self.other = Institution.objects.create(
            name='机构B', slug='sort-b', contact_name='B', contact_email='b@example.com',
        )
        self.user = User.objects.create_user(
            username='sort_user', email='s@example.com', password='pw', institution=self.inst,
        )

    def test_appends_to_end(self):
        from courses.models import Course
        from courses.views import _next_course_sort_order

        self.assertEqual(_next_course_sort_order(self.inst), 1)  # 空列表

        Course.objects.create(is_published=True, title='A', institution=self.inst, author=self.user, sort_order=1)
        Course.objects.create(is_published=True, title='B', institution=self.inst, author=self.user, sort_order=2)
        self.assertEqual(_next_course_sort_order(self.inst), 3)

    def test_scoped_by_institution(self):
        from courses.models import Course
        from courses.views import _next_course_sort_order

        Course.objects.create(is_published=True, title='X', institution=self.other, author=self.user, sort_order=99)
        self.assertEqual(_next_course_sort_order(self.inst), 1)  # 不受其他机构影响
