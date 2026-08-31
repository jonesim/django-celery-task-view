"""The demo home page (buttons that queue tasks), and a branded-page example.

The branded views show the pattern a host project uses to put the Celery Tasks page inside
its own layout: subclass the base views, set template_name, and register the subclasses with
celery_task_urlpatterns (see django_examples/urls.py).
"""
from celery import Celery
from django.conf import settings
from django.shortcuts import redirect
from django.views.generic import TemplateView

from celery_task_view.enhanced_views import CeleryTaskFailuresBaseView, CeleryTaskListBaseView

from . import tasks

DEMO_TASKS = {t.__name__: t for t in (tasks.quick_task, tasks.slow_task, tasks.failing_task,
                                      tasks.chatty_task, tasks.print_task, tasks.long_task)}
TASK_ARGS = {'quick_task': (3, 4)}


class HomeView(TemplateView):
    template_name = 'task_examples/home.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # dicts, not task objects: django templates refuse __name__ / __doc__ lookups
        context['demo_tasks'] = [{'name': t.__name__, 'doc': t.__doc__}
                                 for t in DEMO_TASKS.values()]
        return context


def run_task(request, task_name):
    """Queue a demo task and land on the tasks page.

    ?source=Second sends it to the second worker's broker by url instead of .delay() - the
    same pattern a project uses to relay a task to another deployment's broker.
    """
    task = DEMO_TASKS.get(task_name)
    if task:
        args = TASK_ARGS.get(task_name, ())
        source = request.GET.get('source')
        broker = settings.CELERY_TASK_VIEW_SOURCES.get(source)
        if broker and broker != settings.CELERY_BROKER_URL:
            Celery(broker=broker).send_task(f'task_examples.tasks.{task_name}', args=args)
        else:
            task.delay(*args)
    return redirect('celery_task_view:celery_tasks')


class BrandedCeleryTaskList(CeleryTaskListBaseView):
    permission_required = ()  # demo: open; a real project sets a permission
    template_name = 'task_examples/branded_tasks.html'


class BrandedCeleryTaskFailures(CeleryTaskFailuresBaseView):
    permission_required = ()
    template_name = 'task_examples/branded_tasks.html'
