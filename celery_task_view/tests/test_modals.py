"""The detail modal: content blocks, escaping, live polling and its stop conditions."""
import json
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import Client, override_settings
from django.urls import reverse
from django_modals.helper import base64_json

from celery_task_view import results
from celery_task_view.modals import CeleryTaskModal
from celery_task_view.results import LOG_KEY_PREFIX

from .utils import RedisTestCase, iso_ago, write_meta


def detail(task_id, source='One'):
    modal = CeleryTaskModal()
    modal.slug = {'task_id': task_id, 'source': source}
    modal.request = mock.Mock(path=f'/modal/{task_id}/')
    return modal._detail()


@override_settings(ROOT_URLCONF='celery_task_view.tests.urls')
class ModalContentTests(RedisTestCase):

    def test_finished_task_blocks(self):
        task_id = write_meta(self.client_one, name='app.done', result={'answer': 42},
                             started=iso_ago(30))
        self.client_one.rpush(f'{LOG_KEY_PREFIX}{task_id}', 'log line one')
        html, running = detail(task_id)
        self.assertFalse(running)
        for expected in ('app.done', 'SUCCESS', 'answer', 'log line one', '>Log</h6>'):
            self.assertIn(expected, html)

    def test_failure_shows_traceback(self):
        task_id = write_meta(self.client_one, status='FAILURE', traceback='Boom traceback')
        html, running = detail(task_id)
        self.assertIn('Boom traceback', html)
        self.assertFalse(running)

    def test_running_task_polls(self):
        task_id = write_meta(self.client_one, status='STARTED', date_done=None,
                             started=iso_ago(10))
        html, running = detail(task_id)
        self.assertTrue(running)
        self.assertIn('Running for', html)

    def test_expired_task_warns_and_does_not_poll(self):
        html, running = detail('gone-task')
        self.assertIn('no longer in Redis', html)
        self.assertFalse(running)

    def test_untrusted_content_escaped(self):
        task_id = write_meta(self.client_one, result='<script>alert(1)</script>',
                             kwargs={'x': '<img onerror=1>'})
        html, _ = detail(task_id)
        self.assertNotIn('<script>alert(1)</script>', html)
        self.assertNotIn('<img onerror=1>', html)

    @override_settings(CELERY_TASK_VIEW_DETECT_LOST=True)
    def test_lost_task_labelled_and_stops_polling(self):
        task_id = write_meta(self.client_one, status='STARTED', date_done=None)
        with mock.patch.object(results, 'executing_ids', return_value=set()):
            html, running = detail(task_id)
        self.assertFalse(running)
        self.assertIn('LOST', html)
        self.assertIn('lost in a worker restart', html)


@override_settings(ROOT_URLCONF='celery_task_view.tests.urls')
class ModalPollingTests(RedisTestCase):
    """The self-limiting poll: unique per-task div, re-arm only while running, guarded by the
    div still being in the DOM (the fix for a stale poll overwriting another task's modal)."""

    def setUp(self):
        super().setUp()
        user = get_user_model().objects.create_superuser(username='t', password='t')
        self.client = Client(HTTP_USER_AGENT='Mozilla/5.0',
                             HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.client.force_login(user)

    def modal_url(self, task_id, source='One'):
        return reverse('celery_task_view:celery_task_modal',
                       args=[base64_json({'task_id': task_id, 'source': source})])

    def poll(self, task_id):
        response = self.client.post(self.modal_url(task_id),
                                    json.dumps({'ajax': 'refresh_detail'}),
                                    content_type='application/json')
        commands = json.loads(response.content)
        command = next(c for c in commands if c.get('function') == 'html')
        return command['selector'], command['html']

    def test_initial_render_has_unique_div_and_guarded_script(self):
        task_id = write_meta(self.client_one, status='STARTED', date_done=None)
        content = self.client.get(self.modal_url(task_id)).content.decode()
        self.assertIn(f'celery_task_detail_{task_id}', content)
        self.assertIn('getElementById', content)
        self.assertIn('refresh_detail', content)

    def test_finished_task_renders_without_poll_script(self):
        task_id = write_meta(self.client_one)
        content = self.client.get(self.modal_url(task_id)).content.decode()
        self.assertIn(f'celery_task_detail_{task_id}', content)
        self.assertNotIn('refresh_detail', content)

    def test_poll_targets_own_task_only(self):
        task_a = write_meta(self.client_one, status='STARTED', date_done=None, name='app.aaa')
        task_b = write_meta(self.client_one, status='STARTED', date_done=None, name='app.bbb')
        selector_a, html_a = self.poll(task_a)
        selector_b, html_b = self.poll(task_b)
        self.assertEqual(selector_a, f'#celery_task_detail_{task_a}')
        self.assertEqual(selector_b, f'#celery_task_detail_{task_b}')
        self.assertNotIn(task_b, html_a)
        self.assertIn('app.aaa', html_a)

    def test_poll_rearms_while_running_then_stops(self):
        task_id = write_meta(self.client_one, status='STARTED', date_done=None)
        _, html = self.poll(task_id)
        self.assertIn('refresh_detail', html)
        write_meta(self.client_one, task_id=task_id, status='SUCCESS')
        _, html = self.poll(task_id)
        self.assertNotIn('refresh_detail', html)
        self.assertIn('SUCCESS', html)

    def test_poll_shows_progress_message(self):
        task_id = write_meta(self.client_one, status='PROGRESS', date_done=None,
                             result={'current': 3, 'message': 'Step 3 running'})
        _, html = self.poll(task_id)
        self.assertIn('Step 3 running', html)
        self.assertIn('PROGRESS', html)
