from celery import Celery

from rag_api.settings import get_settings

celery_app = Celery('rag_ingestion', broker=get_settings().redis_url)
celery_app.conf.update(task_default_queue='ingestion', task_serializer='json',
                       accept_content=['json'], task_acks_late=True,
                       task_reject_on_worker_lost=True, worker_prefetch_multiplier=1,
                       broker_connection_retry_on_startup=True,
                       broker_transport_options={'visibility_timeout': 300},
                       task_publish_retry=False, broker_connection_timeout=5)


@celery_app.task(name='rag.ingestion.process', ignore_result=True)
def ingest(job_id):
    from rag_api.ingestion.service import process_job
    process_job(job_id)


@celery_app.task(name='rag.retrieval.build', ignore_result=True)
def build(generation_id):
    from rag_api.retrieval.service import build_index
    build_index(generation_id)


@celery_app.task(name='rag.retention.purge', ignore_result=True)
def purge():
    from rag_api.retention import purge_expired
    purge_expired()
