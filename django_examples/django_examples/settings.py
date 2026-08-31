"""Settings for the django-celery-task-view demo project."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# SECURITY WARNING: demo project only - keep your own secret key secret!
SECRET_KEY = 'demo-only-insecure-key'

DEBUG = True

ALLOWED_HOSTS = ['*']


INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',

    'django_datatables',
    'django_modals',
    'ajax_helpers',
    'django_menus',

    'celery_task_view',
    'task_examples',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'django_examples.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'django_examples.wsgi.application'

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': str(BASE_DIR / 'db.sqlite3'),
    }
}

LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'Europe/London'
USE_I18N = True
USE_TZ = False

STATIC_URL = '/static/'
DEFAULT_AUTO_FIELD = 'django.db.models.AutoField'

# ------------------------------------------------------------------ celery

# each worker container gets its own result-backend db via CELERY_DB (see
# docker-compose.yaml), which is how the demo shows two sources on one page
CELERY_DB = os.getenv('CELERY_DB', '0')
CELERY_BROKER_URL = CELERY_RESULT_BACKEND = f'redis://redis:6379/{CELERY_DB}'
CELERY_ACCEPT_CONTENT = ['application/json']
CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'

# read by the WORKER when it writes the result meta - restart workers after changing
CELERY_RESULT_EXTENDED = True        # without this the meta has no task name / args / worker
CELERY_TASK_TRACK_STARTED = True     # running tasks appear with status STARTED
CELERY_RESULT_EXPIRES = 60 * 60 * 24 * 7

# ------------------------------------------------------- celery_task_view

CELERY_TASK_VIEW_SOURCES = {
    'Main': 'redis://redis:6379/0',
    'Second': 'redis://redis:6379/1',
}
# CELERY_TASK_VIEW_CAPTURE_LOGS = True
# CELERY_TASK_VIEW_LOG_LEVEL = 'INFO'
CELERY_TASK_VIEW_LOG_LINES = 50      # kept small so chatty_task demonstrates the cap

# the default (unbranded) page requires the access_admin permission; send anonymous users
# through the admin login so a superuser can view it
LOGIN_URL = '/admin/login/'
