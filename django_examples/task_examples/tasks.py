"""Demo tasks - each exercises something the Celery Tasks page shows."""
import logging
import time

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task
def quick_task(a, b):
    """Args/kwargs in the row, a result in the modal, a couple of log lines."""
    logger.info('Adding %s and %s', a, b)
    result = a + b
    logger.info('Result is %s', result)
    return result


@shared_task
def slow_task(seconds=15):
    """Stays in STARTED long enough to be watched: sorts to the top of the page, shows a
    growing 'Running for' duration, and its log so far is visible in the modal while it runs."""
    for i in range(seconds):
        logger.info('Working... step %s of %s', i + 1, seconds)
        time.sleep(1)
    return f'Slept for {seconds}s'


@shared_task
def failing_task():
    """A traceback in the modal, and a row on the Failures tab - with the log lines that led
    up to the failure."""
    logger.info('About to divide by zero')
    return 1 / 0


@shared_task
def chatty_task(lines=200):
    """Logs more lines than CELERY_TASK_VIEW_LOG_LINES keeps, demonstrating that the oldest
    lines are trimmed rather than the task's log growing without bound."""
    for i in range(lines):
        logger.info('Chatty line %s of %s', i + 1, lines)
    return f'Logged {lines} lines'


@shared_task
def print_task():
    """print() output is captured too, via celery's worker_redirect_stdouts."""
    print('This line was print()ed, not logged')
    logger.info('And this one was logged normally')
    return 'done'


@shared_task(bind=True)
def long_task(self, minutes=30):
    """A very long runner - open its modal while it runs: the log grows live, and the
    update_state progress message and bar change with it."""
    total = minutes * 12
    for i in range(total):
        logger.info('Long task heartbeat %s of %s (%.1f minutes in)', i + 1, total, (i + 1) / 12)
        self.update_state(state='PROGRESS',
                          meta={'current': i + 1, 'total': total,
                                'message': f'Heartbeat {i + 1} of {total} '
                                           f'({(i + 1) / 12:.1f} minutes in)'})
        time.sleep(5)
    return f'Ran for {minutes} minutes'
