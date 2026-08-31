"""Read Celery task results straight out of Redis.

Celery's Redis result backend holds one ``celery-task-meta-<uuid>`` key per task. Nothing
enumerates those keys, so this module does - it is the data source for the Celery Tasks page.

Sources: the ``CELERY_TASK_VIEW_SOURCES`` setting maps a display label to a Redis result-backend
url, one entry per result backend to show (e.g. one per region / deployment sharing the page).
When the setting is absent the single source is ``CELERY_RESULT_BACKEND``.

The meta blob only carries the task name, args, kwargs and worker when ``CELERY_RESULT_EXTENDED``
is on; anything written before that was enabled shows as ``UNKNOWN_TASK_NAME``.

Celery never records when a task started (only ``date_done``), so ``celery_task_view.signals``
stamps a sibling ``celery-task-start-<uuid>`` key from ``task_prerun``, and optionally captures
the task's log lines into ``celery-task-log-<uuid>``. When the start stamp is present it gives
the duration of finished tasks and the elapsed time of running ones; results older than that
hook have none.

Note the deliberate escaping: values from here are rendered into a datatable, whose column data is
JSON-dumped into an inline ``<script>`` block and inserted into cells as HTML. Task arguments are
not trusted input. ``result``, ``traceback`` and logs are intentionally not exposed as row
values - they belong in the detail modal, which escapes them into a ``<pre>``.
"""

import json
import logging
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import redis
from celery import Celery, states
from django.conf import settings
from django.utils.html import escape

logger = logging.getLogger(__name__)

KEY_PREFIX = 'celery-task-meta-'
START_KEY_PREFIX = 'celery-task-start-'
LOG_KEY_PREFIX = 'celery-task-log-'
UNKNOWN_TASK_NAME = '(name not recorded)'
# a task whose meta says it is running but whose id no worker is executing: the worker was
# restarted or died mid-task, so no final state will ever be written
LOST = 'LOST'
INSPECT_CACHE_SECONDS = 10

SCAN_COUNT = 500
MGET_BATCH = 500
CONNECT_TIMEOUT = 1
SOCKET_TIMEOUT = 3
MAX_ARGUMENT_CHARS = 200
# sorts a still running task above any real timestamp. A finite value rather than float('inf')
# because that serialises as a bare `Infinity`, which is not valid JSON.
IN_FLIGHT_SORT_TS = 99999999999


def sources():
    """``{label: redis_url}`` of the result backends the page shows.

    ``CELERY_TASK_VIEW_SOURCES`` when set; otherwise the project's own result backend under a
    ``'default'`` label (which the views hide as a column when it is the only one).
    """
    configured = getattr(settings, 'CELERY_TASK_VIEW_SOURCES', None)
    if configured:
        return dict(configured)
    return {'default': settings.CELERY_RESULT_BACKEND}


def _client(url):
    return redis.Redis.from_url(
        url,
        decode_responses=True,
        socket_connect_timeout=CONNECT_TIMEOUT,
        socket_timeout=SOCKET_TIMEOUT,
    )


_inspect_cache = {}
_inspect_lock = threading.Lock()


def _broker_urls():
    """``{label: broker_url}`` for lost-task detection - ``CELERY_TASK_VIEW_BROKERS`` when the
    broker is not the same Redis as the result backend, otherwise the sources themselves."""
    configured = getattr(settings, 'CELERY_TASK_VIEW_BROKERS', None)
    if configured:
        return dict(configured)
    return sources()


def _fetch_executing_ids(url, timeout):
    """Task ids the workers on one broker are executing right now.

    An empty reply (no worker answered the broadcast in time) means no worker is alive, so
    nothing is executing. None means unknown (broker unreachable) - the caller must not flag
    anything on unknown.
    """
    app = Celery(broker=url, set_as_current=False)
    try:
        replies = app.control.inspect(timeout=timeout).active()
        if replies is None:
            return set()
        return {t.get('id') for tasks in replies.values() for t in (tasks or [])}
    except Exception:  # noqa: BLE001 - a diagnostics page must never 500 on a dead broker
        return None
    finally:
        try:
            app.close()
        except Exception:  # noqa: BLE001
            pass


def executing_ids(source):
    """Cached set of task ids currently executing on a source's workers; None when detection
    is off, the source has no broker url, or the broker could not be asked."""
    if not getattr(settings, 'CELERY_TASK_VIEW_DETECT_LOST', True):
        return None
    url = _broker_urls().get(source)
    if not url:
        return None
    now = time.monotonic()
    with _inspect_lock:
        cached = _inspect_cache.get(source)
        if cached and cached[0] > now:
            return cached[1]
    ids = _fetch_executing_ids(url, getattr(settings, 'CELERY_TASK_VIEW_INSPECT_TIMEOUT', 1.0))
    with _inspect_lock:
        _inspect_cache[source] = (now + INSPECT_CACHE_SECONDS, ids)
    return ids


def resolve_status(meta, source):
    """The status to display: the stored one, downgraded to LOST when the meta claims the task
    is underway but no worker on that source is executing it.

    RETRY is exempt - a task waiting out its retry countdown sits in the queue, which
    inspect cannot see, and it is not lost.
    """
    status = meta.get('status') or 'UNKNOWN'
    if status in states.READY_STATES or status == states.RETRY:
        return status
    ids = executing_ids(source)
    if ids is not None and meta.get('task_id') not in ids:
        return LOST
    return status


def _source_client(source):
    """Client for a source label, or None for a label that is not configured (e.g. a stale
    modal ref after the setting changed)."""
    url = sources().get(source)
    return _client(url) if url else None


def _iter_raw(source, url):
    """Yield the decoded meta dict for every task result in one source's db.

    Never raises - a source whose Redis is unreachable contributes no rows rather than blanking
    the whole page.
    """
    try:
        client = _client(url)
        # SCAN rather than KEYS: when the broker shares the db it also holds _kombu.binding.*
        # and unacked queues.
        keys = list(client.scan_iter(match=f'{KEY_PREFIX}*', count=SCAN_COUNT))
        for start in range(0, len(keys), MGET_BATCH):
            batch = keys[start:start + MGET_BATCH]
            task_ids = [key[len(KEY_PREFIX):] for key in batch]
            starts = client.mget([f'{START_KEY_PREFIX}{task_id}' for task_id in task_ids])
            for key, task_id, raw, started in zip(batch, task_ids, client.mget(batch), starts):
                if not raw:
                    continue  # expired between the SCAN and the MGET
                try:
                    meta = json.loads(raw)
                except (ValueError, TypeError):
                    logger.warning('Unreadable celery result json in %s', key)
                    continue
                if not isinstance(meta, dict):
                    continue
                meta.setdefault('task_id', task_id)
                meta['date_started'] = started
                yield meta
    except redis.exceptions.RedisError as e:
        logger.warning('Celery results unavailable for source %s: %s', source, e)
    except Exception:  # noqa: BLE001 - a diagnostics page must never 500 on bad data
        logger.exception('Celery results failed for source %s', source)


def _parse_date(value, tz):
    """Parse a celery date_done and move it onto the viewing site's clock.

    With USE_TZ off celery writes a local datetime; when sources run in different timezones the
    aware timestamps are moved onto one clock so they sort comparably. Naive timestamps are left
    alone - there is nothing safe to assume about them.
    """
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except (ValueError, TypeError):
        return None
    if parsed.tzinfo is None:
        return parsed
    return parsed.astimezone(tz)


def format_duration(seconds):
    if seconds is None:
        return ''
    seconds = max(int(round(seconds)), 0)
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f'{hours}h {minutes:02d}m {secs:02d}s'
    if minutes:
        return f'{minutes}m {secs:02d}s'
    return f'{secs}s'


def task_duration(meta, tz, now=None):
    """Seconds from the recorded start to date_done, or to now while the task is still running.

    None when the start was never stamped (results older than the task_prerun hook) or is
    unparseable.
    """
    started = _parse_date(meta.get('date_started'), tz)
    if started is None:
        return None
    ended = _parse_date(meta.get('date_done'), tz)
    if ended is None:
        ended = now or datetime.now(tz)
    if (started.tzinfo is None) != (ended.tzinfo is None):
        return None  # mixed naive/aware timestamps are not comparable
    return (ended - started).total_seconds()


def _summarise_arguments(meta):
    parts = [json.dumps(v, default=str) for v in (meta.get('args'), meta.get('kwargs')) if v]
    text = ', '.join(parts)
    if len(text) > MAX_ARGUMENT_CHARS:
        text = text[:MAX_ARGUMENT_CHARS] + '...'
    return escape(text)


def task_rows(statuses=None):
    """Row dicts for the Celery Tasks datatable, newest first, across every source.

    Rows are plain data plus pre-escaped display strings; anything view-framework specific
    (modal refs etc.) is added by the view.
    """
    tz = ZoneInfo(settings.TIME_ZONE)
    now = datetime.now(tz)
    rows = []
    for source, url in sources().items():
        for meta in _iter_raw(source, url):
            status = resolve_status(meta, source)
            if statuses and status not in statuses:
                continue
            task_id = meta['task_id']
            date_done = _parse_date(meta.get('date_done'), tz)
            # a lost task's elapsed time stopped meaning anything when its worker died
            duration = None if status == LOST else task_duration(meta, tz, now)
            if status == LOST:
                # slot it into the timeline where it began rather than pinning it to the top
                started = _parse_date(meta.get('date_started'), tz)
                sort_ts = started.timestamp() if started and started.tzinfo else IN_FLIGHT_SORT_TS
            else:
                # in-flight tasks have no date_done - sort them to the top, they are the ones
                # someone watching this page is most likely looking for
                sort_ts = date_done.timestamp() if date_done else IN_FLIGHT_SORT_TS
            rows.append({
                'id': task_id,
                'source': escape(source),
                'source_key': source,
                'name': escape(meta.get('name') or UNKNOWN_TASK_NAME),
                'status': status,
                # DateTimeColumn subscripts this key, so it must always be present
                'date_done': date_done,
                'sort_ts': sort_ts,
                # elapsed so far for a running task, total for a finished one
                'duration': format_duration(duration),
                # formatted duration sorts lexicographically - order by the raw seconds instead
                'duration_secs': -1 if duration is None else round(duration, 3),
                'worker': escape(meta.get('worker') or ''),
                'arguments': _summarise_arguments(meta),
            })
    rows.sort(key=lambda r: r['sort_ts'], reverse=True)
    return rows


def task_detail(source, task_id):
    """The full meta dict for one task, re-read live, or None if it has gone."""
    client = _source_client(source)
    if client is None:
        return None
    try:
        raw, started = client.mget([f'{KEY_PREFIX}{task_id}', f'{START_KEY_PREFIX}{task_id}'])
    except redis.exceptions.RedisError as e:
        logger.warning('Celery result lookup failed for %s on source %s: %s', task_id, source, e)
        return None
    if not raw:
        return None
    try:
        meta = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if not isinstance(meta, dict):
        return None
    meta['date_started'] = started
    return meta


def task_logs(source, task_id):
    """The captured log lines for one task (oldest first), or [] when there are none.

    Lines exist only while the worker-side handler in ``celery_task_view.signals`` is installed;
    they share the result's TTL, so a task with a visible row may still have no log (pre-dates
    the handler, or logged nothing at the captured level).
    """
    client = _source_client(source)
    if client is None:
        return []
    try:
        return client.lrange(f'{LOG_KEY_PREFIX}{task_id}', 0, -1)
    except redis.exceptions.RedisError as e:
        logger.warning('Celery log lookup failed for %s on source %s: %s', task_id, source, e)
        return []
