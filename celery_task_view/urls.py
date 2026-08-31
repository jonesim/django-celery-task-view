from django.apps import apps
from django.urls import path

app_name = 'celery_task_view'


if all([apps.is_installed(m) for m in ['django_modals', 'django_datatables', 'django_menus',
                                       'ajax_helpers']]):

    from . import enhanced_views as views
    from . import modals

    def celery_task_urlpatterns(list_view=None, failures_view=None, modal_view=None):
        """Full pattern list with the views swappable, so a branded subclass keeps the URL
        names the tab menu and modal reverse. Host usage:
        path('celery-tasks/', include((celery_task_urlpatterns(list_view=MyView),
                                       'celery_task_view')))"""
        list_view = list_view or views.CeleryTaskListView
        failures_view = failures_view or views.CeleryTaskFailuresView
        modal_view = modal_view or modals.CeleryTaskModal
        return [
            path('', list_view.as_view(), name='celery_tasks'),
            path('failures/', failures_view.as_view(), name='celery_tasks_failures'),
            path('modal/task/<str:base64>/', modal_view.as_view(), name='celery_task_modal'),
        ]

    urlpatterns = celery_task_urlpatterns()

else:

    # there is no basic (non-datatable) page: without the UI apps this app still provides the
    # worker-side signals and the results reader, but no urls
    urlpatterns = []
