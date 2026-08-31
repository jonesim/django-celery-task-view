"""Worker-side hooks: import this module from your project's ``celery.py``.

    import celery_task_view.signals  # noqa: F401

Two things are installed, both best effort - a task must never fail because bookkeeping did:

* ``task_prerun`` stamps ``celery-task-start-<uuid>`` so the page can show durations.
  Celery's result meta only ever holds ``date_done``: TRACK_STARTED writes a STARTED record
  whose date is the start time, but the SUCCESS/FAILURE write replaces the whole blob, so that
  is lost by the time anyone wants to subtract it. The runtime the worker computes only goes
  out as a ``task-succeeded`` event, which nothing here consumes. So the start time is kept in
  a sibling key in the same result db, with the result's own TTL so the pair expire together.

* ``after_setup_logger`` attaches a handler that copies every log record emitted while a task
  is running into ``celery-task-log-<uuid>`` (a capped Redis list with the same TTL). The
  handler is *additional* - the worker's stdout logging is untouched. Records are attributed
  via the process's current task; the prefork pool runs one task at a time per child, so this
  is safe. With ``worker_redirect_stdouts`` on (celery's default) ``print()`` output is caught
  too. Disable with ``CELERY_TASK_VIEW_CAPTURE_LOGS = False``.

Settings (all optional):

* ``CELERY_TASK_VIEW_CAPTURE_LOGS`` - default True
* ``CELERY_TASK_VIEW_LOG_LEVEL`` - default ``'INFO'``
* ``CELERY_TASK_VIEW_LOG_LINES`` - lines kept per task, default 1000

These run in the worker: a change (including enabling ``CELERY_RESULT_EXTENDED`` /
``CELERY_RESULT_EXPIRES``) needs the worker containers restarted to take effect.
"""

import logging
import threading
from datetime import datetime, timezone

from celery._state import get_current_task
from celery.signals import after_setup_logger, task_prerun

logger = logging.getLogger(__name__)

LOG_FORMAT = '%(asctime)s %(levelname)s %(name)s: %(message)s'


def _backend_client(task):
    """The redis-py client behind the task's result backend, or None for a non-redis backend."""
    backend = getattr(task, 'backend', None)
    return getattr(backend, 'client', None)


@task_prerun.connect
def record_task_start(task_id, task, **_):
    from celery_task_view.results import START_KEY_PREFIX  # noqa: PLC0415 - django not ready at import
    client = _backend_client(task)
    if client is None:
        return
    try:
        # backend.expires is CELERY_RESULT_EXPIRES already normalised to whole seconds
        client.set(f'{START_KEY_PREFIX}{task_id}',
                   datetime.now(timezone.utc).isoformat(),
                   ex=task.backend.expires or None)
    except Exception:  # noqa: BLE001
        logger.warning('Could not record start time for celery task %s', task_id, exc_info=True)


class TaskLogHandler(logging.Handler):
    """Copies records emitted during a task into that task's Redis log list.

    Attached to the worker's root logger, so it sees the task's own loggers and any library it
    calls. Records emitted outside a task (worker lifecycle, beat) have no current task and are
    skipped. A thread-local guard stops a Redis failure inside emit() from logging its way back
    into emit().
    """

    def __init__(self, max_lines, level=logging.INFO):
        super().__init__(level=level)
        self.max_lines = max_lines
        self.setFormatter(logging.Formatter(LOG_FORMAT))
        self._local = threading.local()

    def emit(self, record):
        if getattr(self._local, 'in_emit', False):
            return
        self._local.in_emit = True
        try:
            task = get_current_task()
            if task is None or not getattr(task, 'request', None) or not task.request.id:
                return
            client = _backend_client(task)
            if client is None:
                return
            from celery_task_view.results import LOG_KEY_PREFIX  # noqa: PLC0415
            key = f'{LOG_KEY_PREFIX}{task.request.id}'
            pipe = client.pipeline(transaction=False)
            pipe.rpush(key, self.format(record))
            pipe.ltrim(key, -self.max_lines, -1)
            expires = task.backend.expires
            if expires:
                pipe.expire(key, expires)
            pipe.execute()
        except Exception:  # noqa: BLE001 - never let logging break the task
            pass
        finally:
            self._local.in_emit = False


@after_setup_logger.connect
def install_task_log_handler(sender=None, logger=None, **_kwargs):
    """Attach the capture handler to the worker's root logger, once, if enabled.

    Runs in the worker parent before the prefork pool forks, so children inherit it. Settings
    are read here (not at import) - django may not be configured when this module is imported
    from celery.py.
    """
    from django.conf import settings  # noqa: PLC0415
    if logger is None or not getattr(settings, 'CELERY_TASK_VIEW_CAPTURE_LOGS', True):
        return
    if any(isinstance(h, TaskLogHandler) for h in logger.handlers):
        return
    level_name = str(getattr(settings, 'CELERY_TASK_VIEW_LOG_LEVEL', 'INFO')).upper()
    level = logging.getLevelName(level_name)
    if not isinstance(level, int):
        level = logging.INFO
    max_lines = getattr(settings, 'CELERY_TASK_VIEW_LOG_LINES', 1000)
    logger.addHandler(TaskLogHandler(max_lines=max_lines, level=level))
