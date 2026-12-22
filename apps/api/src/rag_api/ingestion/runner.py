"""Run a separate Celery worker plus durable outbox/recovery scheduler locally."""
import subprocess
import sys
import time

from rag_api.ingestion.service import dispatch_outbox, recover_jobs
from rag_api.ingestion.tasks import purge
from rag_api.retrieval.publication import finish_first_publications, prepare_upload_publications
from rag_api.retrieval.service import dispatch_indexes


def main():
    worker = subprocess.Popen([sys.executable, '-m', 'celery', '-A',
                               'rag_api.ingestion.tasks:celery_app', 'worker',
                               '--pool=solo', '--loglevel=INFO', '-Q', 'ingestion'],
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    next_purge = time.monotonic()
    try:
        while worker.poll() is None:
            try:
                recover_jobs()
                dispatch_outbox()
                prepare_upload_publications()
                dispatch_indexes()
                finish_first_publications()
                if time.monotonic() >= next_purge:
                    purge.apply_async(expires=60)
                    next_purge = time.monotonic() + 60
            except Exception:
                print('ingestion scheduler dependency unavailable', flush=True)
            time.sleep(3)
    except KeyboardInterrupt:
        pass
    finally:
        worker.terminate()
        try:
            worker.wait(timeout=10)
        except subprocess.TimeoutExpired:
            worker.kill()
            worker.wait()


if __name__ == '__main__':
    main()
