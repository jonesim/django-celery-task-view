"""Minimal urlconf so the view tests do not depend on any host project's urls."""
from django.urls import include, path

urlpatterns = [
    path('celery-tasks/', include('celery_task_view.urls')),
]
