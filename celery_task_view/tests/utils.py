"""Shared test scaffolding.

Tests need a real Redis (the reader is SCAN/MGET against one) but must never touch a real
result db, so they use two scratch logical dbs - 8 and 9 by default, overridable with
``CELERY_TASK_VIEW_TEST_REDIS`` / ``_2``. Anything else is refused before a flush can happen.

Lost-task detection is off in the base class: it broadcasts to a broker with a timeout, which
would make every row test slow and flaky. The detection tests turn it back on with
``executing_ids`` patched.
"""
import json
import os
import uuid
from datetime import datetime, timedelta, timezone as dt_timezone

import redis as redis_lib
from django.test import TestCase, override_settings

from celery_task_view import results

TEST_REDIS = os.environ.get('CELERY_TASK_VIEW_TEST_REDIS', 'redis://redis:6379/8')
TEST_REDIS_2 = os.environ.get('CELERY_TASK_VIEW_TEST_REDIS_2', 'redis://redis:6379/9')


def scratch_client(url):
    db = url.rsplit('/', 1)[-1]
    if db not in ('8', '9'):
        raise AssertionError(f'refusing to use non-scratch redis db in tests: {url}')
    return redis_lib.Redis.from_url(url, decode_responses=True)


def write_meta(client, task_id=None, status='SUCCESS', name='app.tasks.example', args=(1,),
               kwargs=None, result='ok', traceback=None, worker='w@host', date_done='now',
               started=None, raw=None):
    """Store a result meta the way celery's redis backend does (extended fields included).

    date_done='now' stamps the current utc time; pass None for a non-ready state, or an
    isoformat string. started (isoformat) also writes the task_prerun start-stamp key.
    """
    task_id = task_id or str(uuid.uuid4())
    if raw is None:
        if date_done == 'now':
            date_done = datetime.now(dt_timezone.utc).isoformat()
        raw = json.dumps({'status': status, 'result': result, 'traceback': traceback,
                          'children': [], 'date_done': date_done, 'name': name,
                          'args': list(args), 'kwargs': kwargs or {}, 'worker': worker,
                          'retries': 0, 'queue': 'celery', 'task_id': task_id})
    client.set(f'{results.KEY_PREFIX}{task_id}', raw)
    if started:
        client.set(f'{results.START_KEY_PREFIX}{task_id}', started)
    return task_id


def iso_ago(seconds):
    return (datetime.now(dt_timezone.utc) - timedelta(seconds=seconds)).isoformat()


@override_settings(CELERY_TASK_VIEW_SOURCES={'One': TEST_REDIS, 'Two': TEST_REDIS_2},
                   CELERY_TASK_VIEW_DETECT_LOST=False)
class RedisTestCase(TestCase):

    def setUp(self):
        super().setUp()
        self.client_one = scratch_client(TEST_REDIS)
        self.client_two = scratch_client(TEST_REDIS_2)
        self.client_one.flushdb()
        self.client_two.flushdb()
        results._inspect_cache.clear()

    def tearDown(self):
        self.client_one.flushdb()
        self.client_two.flushdb()
        super().tearDown()
