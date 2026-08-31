from django.contrib import admin
from django.urls import include, path

from task_examples import views
from task_examples.views import BrandedCeleryTaskFailures, BrandedCeleryTaskList
from celery_task_view.urls import celery_task_urlpatterns

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', views.HomeView.as_view(), name='home'),
    path('run/<str:task_name>/', views.run_task, name='run_task'),
    # the standard, unbranded page
    path('celery-tasks/', include('celery_task_view.urls')),
    # branded example (see task_examples/views.py). Both instances share the
    # 'celery_task_view' namespace so internal links resolve to the first-registered one
    # (/celery-tasks/); a real project mounts only one of the two.
    path('branded-celery-tasks/', include((celery_task_urlpatterns(
        list_view=BrandedCeleryTaskList, failures_view=BrandedCeleryTaskFailures),
        'celery_task_view'))),
]
