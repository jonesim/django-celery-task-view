"""The task detail modal - full meta, result, traceback and captured logs for one task.

``CeleryTaskModalMixin`` carries the content so a host project can re-base it onto its own modal
class (e.g. one adding permission checks): ``class MyModal(MyPermissionModal, CeleryTaskModalMixin)``
- see the README.
"""

import json
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils.html import escape
from django_modals.modals import Modal

from .results import LOST, format_duration, resolve_status, task_detail, task_duration, task_logs


class CeleryTaskModalMixin:
    """While the task is still running the modal polls its own url every ``refresh_ms`` and
    swaps the whole detail in place, so status, duration and the log update live.

    The poll is self-limiting: the rendered detail carries a div id unique to the task, and the
    next poll is scheduled by an inline script that only fires while that div is still in the
    DOM. So closing the modal stops the polling within one interval, opening another task's
    modal cannot be overwritten by a stale poll from the first (each targets its own div, and a
    poll whose div has gone renders nothing and schedules nothing), and stacked modals each
    update themselves. Polling also ends the natural way: a poll that finds the task finished
    renders the final state without a next-poll script."""

    modal_title = 'Celery task'
    size = 'xl'
    refresh_ms = 2000

    def _div_id(self):
        return f'celery_task_detail_{self.slug.get("task_id", "")}'

    def _poll_script(self):
        """Schedules the next poll, only if this task's detail div is still on the page.

        jQuery executes inline scripts when the html is inserted, so each rendered detail
        (initial or polled) arms exactly one follow-up."""
        div_id = json.dumps(self._div_id())
        url = json.dumps(self.request.path)
        return (f'<script>setTimeout(function() {{'
                f'if (document.getElementById({div_id})) '
                f'ajax_helpers.post_json({{url: {url}, data: {{ajax: "refresh_detail"}}}});'
                f'}}, {int(self.refresh_ms)});</script>')

    def ajax_refresh_detail(self, **_kwargs):
        """One poll: re-render this task's detail in place (a no-op if its modal has gone)."""
        html, running = self._detail()
        if running:
            html += self._poll_script()
        return self.command_response('html', selector=f'#{self._div_id()}', html=html)

    @staticmethod
    def _block(title, value):
        if value in (None, '', [], {}):
            return ''
        if not isinstance(value, str):
            value = json.dumps(value, indent=2, default=str)
        return (f'<h6 class="mt-3">{escape(title)}</h6>'
                f'<pre class="small border rounded p-2 bg-light" '
                f'style="max-height:22rem;overflow:auto">{escape(value)}</pre>')

    def modal_content(self):
        html, running = self._detail()
        if running:
            html += self._poll_script()
        return f'<div id="{self._div_id()}">{html}</div>'

    def _detail(self):
        """(detail html, still running) - shared by the initial render and each poll."""
        task_id = self.slug.get('task_id')
        source = self.slug.get('source')
        meta = task_detail(source, task_id) if task_id else None
        if meta is None:
            return ('<div class="alert alert-warning mb-0">This result is no longer in Redis - it '
                    'has expired, or Redis is unreachable.</div>'), False

        meta.setdefault('task_id', task_id)
        status = resolve_status(meta, source)
        duration = None if status == LOST else task_duration(meta, ZoneInfo(settings.TIME_ZONE))
        running = not meta.get('date_done') and status != LOST
        summary = [('Task id', task_id)]
        if len(getattr(settings, 'CELERY_TASK_VIEW_SOURCES', {}) or {}) > 1:
            summary.append(('Source', source))
        summary += [('Name', meta.get('name') or '-'),
                    ('Status', status),
                    ('Worker', meta.get('worker') or '-'),
                    ('Queue', meta.get('queue') or '-'),
                    ('Retries', meta.get('retries')),
                    ('Started', meta.get('date_started') or '-'),
                    ('Completed', meta.get('date_done') or '-'),
                    ('Running for' if running else 'Duration', format_duration(duration) or '-')]
        if status == LOST:
            summary.append(('', 'No worker is executing this task - it was lost in a worker '
                                'restart and no final state will be written'))
        rows = ''.join(f'<tr><th class="pr-3 text-nowrap">{escape(str(k))}</th>'
                       f'<td>{escape(str(v))}</td></tr>'
                       for k, v in summary if v is not None)
        log_lines = task_logs(source, task_id)
        return (f'<table class="table table-sm w-auto">{rows}</table>'
                + self._block('Args', meta.get('args'))
                + self._block('Kwargs', meta.get('kwargs'))
                + self._block('Result', meta.get('result'))
                + self._block('Traceback', meta.get('traceback'))
                + self._block('Log', '\n'.join(log_lines))), running


class CeleryTaskModal(CeleryTaskModalMixin, Modal):
    pass
