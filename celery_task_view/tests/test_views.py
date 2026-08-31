"""The list and failures pages, driven through the test client.

django_datatables' detect_device requires a User-Agent header, and modal/ajax posts need both
a JSON body and the XMLHttpRequest header - without them the ajax dispatch falls through.
"""
from django.contrib.auth import get_user_model
from django.test import Client, override_settings

from celery_task_view.enhanced_views import CeleryTaskFailuresBaseView
from celery_task_view.results import LOST

from .utils import TEST_REDIS, RedisTestCase, write_meta


@override_settings(ROOT_URLCONF='celery_task_view.tests.urls')
class ViewTestCase(RedisTestCase):

    def setUp(self):
        super().setUp()
        user = get_user_model().objects.create_superuser(username='t', password='t')
        self.client = Client(HTTP_USER_AGENT='Mozilla/5.0')
        self.client.force_login(user)


class ListViewTests(ViewTestCase):

    def test_anonymous_redirected(self):
        response = Client(HTTP_USER_AGENT='Mozilla/5.0').get('/celery-tasks/')
        self.assertEqual(response.status_code, 302)

    def test_renders_rows_from_both_sources(self):
        write_meta(self.client_one, name='app.alpha')
        write_meta(self.client_two, name='app.beta')
        response = self.client.get('/celery-tasks/')
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        for expected in ('app.alpha', 'app.beta', 'All Tasks', 'Failures'):
            self.assertIn(expected, content)

    def test_multi_source_shows_source_column(self):
        write_meta(self.client_one)
        self.assertIn('Source', self.client.get('/celery-tasks/').content.decode())

    @override_settings(CELERY_TASK_VIEW_SOURCES={'One': TEST_REDIS})
    def test_single_source_hides_source_column(self):
        write_meta(self.client_one)
        content = self.client.get('/celery-tasks/').content.decode()
        self.assertEqual(content.count('>Source<'), 0)

    def test_escaped_arguments_in_page(self):
        write_meta(self.client_one, args=('<script>alert(1)</script>',))
        self.assertNotIn('<script>alert(1)</script>',
                         self.client.get('/celery-tasks/').content.decode())


class FailuresViewTests(ViewTestCase):

    def test_only_failure_statuses(self):
        write_meta(self.client_one, name='app.ok', status='SUCCESS')
        write_meta(self.client_one, name='app.bad', status='FAILURE')
        content = self.client.get('/celery-tasks/failures/').content.decode()
        self.assertIn('app.bad', content)
        self.assertNotIn('app.ok', content)

    def test_lost_included_in_failures_statuses(self):
        self.assertIn(LOST, CeleryTaskFailuresBaseView.statuses)
