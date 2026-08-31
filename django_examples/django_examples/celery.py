import os

from celery import Celery

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'django_examples.settings')

app = Celery('examples')
app.config_from_object('django.conf:settings', namespace='CELERY')
app.autodiscover_tasks()

# installs the start-time stamp (durations) and the per-task log capture
import celery_task_view.signals  # noqa: F401, E402
