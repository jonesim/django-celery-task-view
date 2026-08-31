"""The Redis reader: sources, row building, escaping, durations, lost detection."""
from datetime import datetime, timedelta, timezone as dt_timezone
from unittest import mock
from zoneinfo import ZoneInfo

from django.test import override_settings

from celery_task_view import results
from celery_task_view.results import (LOST, UNKNOWN_TASK_NAME, format_duration, resolve_status,
                                      sources, task_detail, task_duration, task_logs, task_rows)

from .utils import TEST_REDIS, TEST_REDIS_2, RedisTestCase, iso_ago, write_meta


class SourcesTests(RedisTestCase):

    def test_configured_sources(self):
        self.assertEqual(sources(), {'One': TEST_REDIS, 'Two': TEST_REDIS_2})

    @override_settings(CELERY_TASK_VIEW_SOURCES=None, CELERY_RESULT_BACKEND='redis://x:6379/0')
    def test_falls_back_to_result_backend(self):
        self.assertEqual(sources(), {'default': 'redis://x:6379/0'})


class TaskRowsTests(RedisTestCase):

    def test_rows_from_both_sources(self):
        write_meta(self.client_one, name='app.one')
        write_meta(self.client_two, name='app.two')
        rows = task_rows()
        self.assertEqual({(r['name'], r['source']) for r in rows},
                         {('app.one', 'One'), ('app.two', 'Two')})

    def test_status_filter(self):
        write_meta(self.client_one, status='SUCCESS')
        failed = write_meta(self.client_one, status='FAILURE')
        rows = task_rows(statuses=('FAILURE',))
        self.assertEqual([r['id'] for r in rows], [failed])

    def test_running_sorts_above_finished(self):
        write_meta(self.client_one, status='SUCCESS', name='app.done')
        write_meta(self.client_one, status='STARTED', name='app.running', date_done=None)
        rows = task_rows()
        self.assertEqual([r['name'] for r in rows], ['app.running', 'app.done'])
        self.assertEqual(rows[0]['date_done'], None)

    def test_finished_sort_newest_first_across_offsets(self):
        # same instant written with different utc offsets must compare equal, not by wall clock
        t = datetime(2026, 8, 31, 12, 0, tzinfo=dt_timezone.utc)
        write_meta(self.client_one, name='app.older',
                   date_done=(t - timedelta(minutes=5)).isoformat())
        write_meta(self.client_two, name='app.newer',
                   date_done=t.astimezone(dt_timezone(timedelta(hours=2))).isoformat())
        self.assertEqual([r['name'] for r in task_rows()], ['app.newer', 'app.older'])

    def test_duration_from_start_stamp(self):
        done = datetime.now(dt_timezone.utc)
        write_meta(self.client_one, date_done=done.isoformat(),
                   started=(done - timedelta(seconds=100)).isoformat())
        row = task_rows()[0]
        self.assertEqual(row['duration'], '1m 40s')
        self.assertEqual(row['duration_secs'], 100)

    def test_no_start_stamp_means_no_duration(self):
        write_meta(self.client_one)
        row = task_rows()[0]
        self.assertEqual(row['duration'], '')
        self.assertEqual(row['duration_secs'], -1)

    def test_running_duration_elapsed_so_far(self):
        write_meta(self.client_one, status='STARTED', date_done=None, started=iso_ago(90))
        self.assertEqual(task_rows()[0]['duration'], '1m 30s')

    def test_untrusted_values_escaped(self):
        write_meta(self.client_one, name='<b>x</b>', args=('<script>alert(1)</script>',),
                   worker='<i>w</i>')
        row = task_rows()[0]
        for field in ('name', 'arguments', 'worker'):
            self.assertNotIn('<', row[field].replace('&lt;', ''))

    def test_missing_name_labelled(self):
        write_meta(self.client_one, name=None)
        self.assertEqual(task_rows()[0]['name'], UNKNOWN_TASK_NAME)

    def test_unreadable_json_skipped(self):
        write_meta(self.client_one, raw='not json', task_id='bad')
        write_meta(self.client_one, name='app.good')
        rows = task_rows()
        self.assertEqual([r['name'] for r in rows], ['app.good'])

    @override_settings(CELERY_TASK_VIEW_SOURCES={'One': TEST_REDIS,
                                                 'Dead': 'redis://nowhere.invalid:6379/8'})
    def test_unreachable_source_contributes_nothing(self):
        write_meta(self.client_one)
        self.assertEqual(len(task_rows()), 1)


class DetailAndLogsTests(RedisTestCase):

    def test_task_detail_round_trip(self):
        task_id = write_meta(self.client_two, name='app.detail', started=iso_ago(5))
        meta = task_detail('Two', task_id)
        self.assertEqual(meta['name'], 'app.detail')
        self.assertTrue(meta['date_started'])

    def test_task_detail_missing_or_bad_source(self):
        self.assertIsNone(task_detail('Two', 'no-such-task'))
        self.assertIsNone(task_detail('Nowhere', 'x'))

    def test_task_logs_round_trip(self):
        self.client_one.rpush(f'{results.LOG_KEY_PREFIX}tid', 'line one', 'line two')
        self.assertEqual(task_logs('One', 'tid'), ['line one', 'line two'])
        self.assertEqual(task_logs('One', 'other'), [])
        self.assertEqual(task_logs('Nowhere', 'tid'), [])


class DurationUnitTests(RedisTestCase):

    def test_format_duration(self):
        self.assertEqual(format_duration(None), '')
        self.assertEqual(format_duration(5), '5s')
        self.assertEqual(format_duration(65), '1m 05s')
        self.assertEqual(format_duration(3661), '1h 01m 01s')

    def test_mixed_naive_aware_not_comparable(self):
        tz = ZoneInfo('Europe/London')
        meta = {'date_started': '2026-08-31T10:00:00',  # naive
                'date_done': '2026-08-31T10:01:00+00:00'}
        self.assertIsNone(task_duration(meta, tz))


@override_settings(CELERY_TASK_VIEW_DETECT_LOST=True)
class LostDetectionTests(RedisTestCase):

    def test_ready_states_never_checked(self):
        with mock.patch.object(results, '_fetch_executing_ids') as fetch:
            self.assertEqual(resolve_status({'status': 'SUCCESS', 'task_id': 't'}, 'One'),
                             'SUCCESS')
            fetch.assert_not_called()

    def test_retry_exempt(self):
        with mock.patch.object(results, '_fetch_executing_ids') as fetch:
            self.assertEqual(resolve_status({'status': 'RETRY', 'task_id': 't'}, 'One'), 'RETRY')
            fetch.assert_not_called()

    def test_executing_task_keeps_status(self):
        with mock.patch.object(results, 'executing_ids', return_value={'t'}):
            self.assertEqual(resolve_status({'status': 'STARTED', 'task_id': 't'}, 'One'),
                             'STARTED')

    def test_not_executing_becomes_lost(self):
        with mock.patch.object(results, 'executing_ids', return_value=set()):
            self.assertEqual(resolve_status({'status': 'PROGRESS', 'task_id': 't'}, 'One'), LOST)

    def test_unknown_flags_nothing(self):
        with mock.patch.object(results, 'executing_ids', return_value=None):
            self.assertEqual(resolve_status({'status': 'STARTED', 'task_id': 't'}, 'One'),
                             'STARTED')

    def test_lost_row_shape(self):
        write_meta(self.client_one, status='STARTED', date_done=None, started=iso_ago(600))
        write_meta(self.client_one, status='STARTED', date_done=None, name='app.alive',
                   task_id='alive')
        with mock.patch.object(results, 'executing_ids', return_value={'alive'}):
            rows = task_rows()
        lost = next(r for r in rows if r['status'] == LOST)
        self.assertEqual(lost['duration'], '')
        # slots in at its start time instead of pinning to the top with genuine runners
        self.assertLess(lost['sort_ts'], results.IN_FLIGHT_SORT_TS)
        self.assertEqual(rows[0]['name'], 'app.alive')

    @override_settings(CELERY_TASK_VIEW_DETECT_LOST=False)
    def test_detection_off(self):
        self.assertIsNone(results.executing_ids('One'))

    def test_inspect_cache(self):
        with mock.patch.object(results, '_fetch_executing_ids', return_value={'x'}) as fetch:
            self.assertEqual(results.executing_ids('One'), {'x'})
            self.assertEqual(results.executing_ids('One'), {'x'})
            self.assertEqual(fetch.call_count, 1)

    def test_no_broker_url_for_source(self):
        self.assertIsNone(results.executing_ids('Nowhere'))
