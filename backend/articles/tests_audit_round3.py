import uuid

from django.test import Client, override_settings
from rest_framework.test import APIClient, APITestCase

from articles.models import Article
from users.models import Institution, User


class ArticleAuditBase(APITestCase):
    def setUp(self):
        self.client = APIClient()
        self.content_inst = Institution.objects.create(
            name="科晟内容", slug="content-articles", contact_name="C", contact_email="c@example.com",
        )
        other_inst = Institution.objects.create(
            name="历史机构", slug="other-articles", contact_name="O", contact_email="o@example.com",
        )
        self.admins = [
            User.objects.create_superuser(username=f"operator{i}", email=f"op{i}@example.com", password="Pass12345!")
            for i in range(2)
        ]
        actors = [str(uuid.uuid4()), str(uuid.uuid4())]
        self.config = override_settings(
            UNIMIND_CONTENT_INSTITUTION_ID=str(self.content_inst.id),
            UNIMIND_DIRECTUS_ADMIN_MAP=dict(zip(actors, [admin.pk for admin in self.admins])),
        )
        self.config.enable()
        self.addCleanup(self.config.disable)
        self.client.force_authenticate(user=self.admins[0])
        self.other_inst = other_inst


class ArticleArchiveTests(ArticleAuditBase):
    def test_existing_articles_remain_scoped_and_read_only(self):
        article = Article.objects.create(title='受管文章', content='正文', institution=self.content_inst)
        other = Article.objects.create(title='其他机构文章', content='其他正文', institution=self.other_inst)
        path = f'/api/articles/{article.pk}/'
        self.assertEqual(self.client.get(path).data['content'], '正文')
        self.assertEqual(self.client.patch(path, {'title': 'new'}, format='json').status_code, 405)
        self.assertEqual(self.client.delete(path).status_code, 405)
        self.assertEqual(self.client.get(f'/api/articles/{other.pk}/').status_code, 404)
        self.assertEqual(self.client.get('/api/articles/').status_code, 404)

        archive = Client()
        archive.force_login(self.admins[0])
        listing = archive.get('/admin/articles/article/')
        self.assertContains(listing, article.title)
        self.assertNotContains(listing, other.title)
        self.assertEqual(archive.get(f'/admin/articles/article/{article.pk}/change/').status_code, 200)
        self.assertEqual(archive.get('/admin/articles/article/add/').status_code, 403)
