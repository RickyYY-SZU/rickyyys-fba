from celery import Celery
from sqlalchemy.exc import OperationalError

from app.core.config import settings
from app.service.processor import process_task


celery_app = Celery('fba_lite', broker=settings.celery_broker_url)
celery_app.conf.update(
    task_serializer='json', accept_content=['json'], task_ignore_result=True,
    task_acks_late=True, task_reject_on_worker_lost=True, worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True, broker_connection_timeout=5,
    broker_transport_options={'socket_connect_timeout': 5, 'socket_timeout': 5},
)


@celery_app.task(name='tasks.analyze', autoretry_for=(OperationalError,),
                 retry_backoff=True, retry_kwargs={'max_retries': 3})
def analyze_task(task_id: int, dispatch_id: str) -> str:
    return process_task(task_id, dispatch_id)
