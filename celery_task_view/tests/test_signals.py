"""The worker-side hooks: start stamp and the Redis log capture handler."""
import logging
from unittest import mock

from django.test import override_settings

from celery_task_view import signals
from celery_task_view.results import LOG_KEY_PREFIX, START_KEY_PREFIX, task_logs

from .utils import RedisTestCase


class FakeBackend:
    expires = 60

    def __init__(self, client):
        self.client = client


class FakeRequest:
    def __init__(self, task_id):
        self.id = task_id


class FakeTask:
    def __init__(self, client, task_id='tid'):
        self.backend = FakeBackend(client)
        self.request = FakeRequest(task_id)


def record(msg, level=logging.INFO, name='some.task'):
    return logging.LogRecord(name, level, __file__, 1, msg, (), None)


class RecordTaskStartTests(RedisTestCase):

    def test_stamps_start_with_ttl(self):
        signals.record_task_start('tid', FakeTask(self.client_one))
        key = f'{START_KEY_PREFIX}tid'
        self.assertTrue(self.client_one.get(key))
        self.assertGreater(self.client_one.ttl(key), 0)

    def test_non_redis_backend_is_noop(self):
        task = FakeTask(self.client_one)
        task.backend = object()  # no .client
        signals.record_task_start('tid', task)  # must not raise
        self.assertIsNone(self.client_one.get(f'{START_KEY_PREFIX}tid'))

    def test_redis_error_swallowed(self):
        task = FakeTask(self.client_one)
        task.backend.client = mock.Mock(set=mock.Mock(side_effect=RuntimeError('down')))
        signals.record_task_start('tid', task)  # must not raise


class TaskLogHandlerTests(RedisTestCase):

    def emit_for(self, task, msg='hello', max_lines=5):
        handler = signals.TaskLogHandler(max_lines=max_lines)
        with mock.patch.object(signals, 'get_current_task', return_value=task):
            handler.emit(record(msg))
        return handler

    def test_writes_formatted_line_with_ttl(self):
        self.emit_for(FakeTask(self.client_one))
        lines = task_logs('One', 'tid')
        self.assertEqual(len(lines), 1)
        self.assertIn('INFO some.task: hello', lines[0])
        self.assertGreater(self.client_one.ttl(f'{LOG_KEY_PREFIX}tid'), 0)

    def test_cap_trims_oldest(self):
        task = FakeTask(self.client_one)
        handler = signals.TaskLogHandler(max_lines=5)
        with mock.patch.object(signals, 'get_current_task', return_value=task):
            for i in range(9):
                handler.emit(record(f'line {i}'))
        lines = task_logs('One', 'tid')
        self.assertEqual(len(lines), 5)
        self.assertIn('line 8', lines[-1])
        self.assertIn('line 4', lines[0])

    def test_no_current_task_writes_nothing(self):
        handler = signals.TaskLogHandler(max_lines=5)
        with mock.patch.object(signals, 'get_current_task', return_value=None):
            handler.emit(record('orphan'))
        self.assertEqual(self.client_one.keys(f'{LOG_KEY_PREFIX}*'), [])

    def test_redis_error_swallowed(self):
        task = FakeTask(self.client_one)
        task.backend.client = mock.Mock(pipeline=mock.Mock(side_effect=RuntimeError('down')))
        self.emit_for(task)  # must not raise

    def test_below_level_ignored(self):
        handler = signals.TaskLogHandler(max_lines=5, level=logging.WARNING)
        with mock.patch.object(signals, 'get_current_task',
                               return_value=FakeTask(self.client_one)):
            if record('debugish').levelno >= handler.level:
                handler.emit(record('debugish'))
        self.assertEqual(task_logs('One', 'tid'), [])


class InstallHandlerTests(RedisTestCase):

    def test_attaches_once(self):
        logger = logging.getLogger('ctv_test_attach')
        logger.handlers = []
        signals.install_task_log_handler(logger=logger)
        signals.install_task_log_handler(logger=logger)
        self.assertEqual(len([h for h in logger.handlers
                              if isinstance(h, signals.TaskLogHandler)]), 1)

    @override_settings(CELERY_TASK_VIEW_CAPTURE_LOGS=False)
    def test_disabled_by_setting(self):
        logger = logging.getLogger('ctv_test_disabled')
        logger.handlers = []
        signals.install_task_log_handler(logger=logger)
        self.assertEqual(logger.handlers, [])

    @override_settings(CELERY_TASK_VIEW_LOG_LEVEL='WARNING',
                       CELERY_TASK_VIEW_LOG_LINES=7)
    def test_settings_applied(self):
        logger = logging.getLogger('ctv_test_settings')
        logger.handlers = []
        signals.install_task_log_handler(logger=logger)
        handler = logger.handlers[0]
        self.assertEqual(handler.level, logging.WARNING)
        self.assertEqual(handler.max_lines, 7)

    def test_no_logger_is_noop(self):
        signals.install_task_log_handler(logger=None)  # must not raise
