"""The Celery Tasks page, built on django-datatables / django-menus / django-modals.

The whole UI renders to a single HTML string in ``context['celery_tasks_content']`` so it can be
dropped into a host project's own branded template (the same pattern as django-cloud-backup's
``backup_content``). Subclass the base views, set ``template_name``, and register the subclasses
with ``celery_task_urlpatterns`` - see the README. The unbranded default views render a
standalone page.

The table is list backed (``model = None``, ``table.table_data``), so django_datatables inlines
the whole array into the page and DataTables sorts, searches and pages it client side. There is
no server side paging available for this shape, hence ``max_records``.
"""

from django.contrib.auth.mixins import PermissionRequiredMixin
from django.template.loader import render_to_string
from django.utils.safestring import mark_safe
from django_datatables.columns import DatatableColumn, DateTimeColumn
from django_datatables.datatables import DatatableView
from django_menus.menu import MenuItem, MenuMixin
from django_modals.datatables import EditColumn
from django_modals.helper import base64_json

from .results import LOST, sources, task_rows


class CeleryContentMixin:
    """Renders the tab menu and datatable to a single HTML string in
    ``context['celery_tasks_content']`` using content_template, so the page can be embedded in a
    host project's own branded template. That template must still include the
    ajax_helpers/datatables/modals libs and ``{{ ajax_helpers_script }}``."""

    content_template = 'celery_task_view/tasks_content.html'

    def render_to_response(self, context, **response_kwargs):
        context['celery_tasks_content'] = mark_safe(
            render_to_string(self.content_template, context, request=self.request))
        return super().render_to_response(context, **response_kwargs)


class CeleryTaskListBaseView(CeleryContentMixin, PermissionRequiredMixin, MenuMixin,
                             DatatableView):

    permission_required = 'access_admin'
    page_title = 'Celery Tasks'
    model = None
    statuses = None
    max_records = 5000
    modal_url_name = 'celery_task_view:celery_task_modal'

    def setup_menu(self):
        self.add_menu('tabs', menu_type='tabs').add_items(
            MenuItem('celery_task_view:celery_tasks', 'All Tasks',
                     active=self.statuses is None),
            MenuItem('celery_task_view:celery_tasks_failures', 'Failures',
                     active=self.statuses is not None),
        )

    @staticmethod
    def multi_source():
        return len(sources()) > 1

    def setup_table(self, table):
        # column_name is passed explicitly on every non string column: without it the column is
        # named after its class, which breaks find_column and collides when a class is reused.
        multi = self.multi_source()
        columns = ['.id']
        if multi:
            columns.append(DatatableColumn(column_name='source', field='source',
                                           title='Source'))
        columns += [
            'name',
            'status',
            DateTimeColumn(column_name='date_done', field='date_done', title='Completed'),
            DatatableColumn(column_name='duration', field='duration', title='Duration'),
            'worker',
            DatatableColumn(column_name='arguments', field='arguments',
                            title='Args / Kwargs'),
            '.sort_ts',
            '.duration_secs',
            EditColumn(modal_name=self.modal_url_name, column_name='view', field='ref',
                       base64=True, button_text='View'),
        ]
        table.add_columns(*columns)
        table.max_records = self.max_records
        rows = task_rows(statuses=self.statuses)
        for row in rows:
            # the modal ref is framework specific, so it is built here rather than in results
            row['ref'] = base64_json({'task_id': row['id'], 'source': row.pop('source_key')})
        table.table_data = rows
        # the Completed cell is a formatted string, which would sort lexicographically - order it
        # by the hidden epoch column instead
        table.column('date_done').column_defs['orderData'] = table.find_column('sort_ts')[1]
        table.column('duration').column_defs['orderData'] = table.find_column('duration_secs')[1]
        table.sort('-date_done')
        filters = ['source', 'status', 'name'] if multi else ['status', 'name']
        table.add_js_filters('pivot', *filters, collapsed=True)


class CeleryTaskFailuresBaseView(CeleryTaskListBaseView):
    """Filtered before max_records, so old failures cannot hide behind recent successes."""

    page_title = 'Celery Task Failures'
    statuses = ('FAILURE', 'RETRY', 'REVOKED', LOST)


class CeleryTaskListView(CeleryTaskListBaseView):

    template_name = 'celery_task_view/tasks.html'


class CeleryTaskFailuresView(CeleryTaskFailuresBaseView):

    template_name = 'celery_task_view/tasks.html'
