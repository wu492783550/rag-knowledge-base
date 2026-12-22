"""Run real P1 browser checks with an isolated Worker and guaranteed process cleanup."""
import os
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path

import httpx
import psutil

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / 'apps/web'
BASE_URL = 'http://127.0.0.1:15173'


def stop_tree(process):
    try:
        parent = psutil.Process(process.pid)
        children = parent.children(recursive=True)
        for child in [parent, *reversed(children)]:
            try:
                child.kill()
            except psutil.NoSuchProcess:
                pass
        psutil.wait_procs([*children, parent], timeout=10)
    except psutil.NoSuchProcess:
        pass
    process.wait(timeout=10)


def start_service(stack, name, command, reports):
    log = stack.enter_context((reports / f'browser-{name}.log').open('w', encoding='utf-8'))
    process = subprocess.Popen(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    stack.callback(stop_tree, process)
    return process


def main():
    os.environ.setdefault('RAG_CONFIG_FILE', str(ROOT / '.local/test-app.json'))
    from rag_api.settings import get_settings
    get_settings.cache_clear()
    if get_settings().mysql.database != 'rag_p1_test':
        raise SystemExit('Browser checks require the isolated rag_p1_test database.')
    if not (WEB / 'dist/index.html').is_file():
        raise SystemExit('Build the Web application before running browser checks.')
    reports = ROOT / '.local/reports'
    reports.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        worker = start_service(stack, 'worker', [sys.executable, '-m', 'rag_api.ingestion.runner'], reports)
        api = start_service(stack, 'api', [sys.executable, '-m', 'uvicorn', 'scripts.serve_knowledge:app',
                            '--host', '127.0.0.1', '--port', '15173'], reports)
        from rag_api.ingestion.tasks import celery_app

        deadline = time.monotonic() + 30
        with httpx.Client(base_url=BASE_URL, timeout=1, trust_env=False) as client:
            while time.monotonic() < deadline:
                if worker.poll() is not None or api.poll() is not None:
                    raise RuntimeError('Browser test services exited; inspect the local logs.')
                try:
                    ready = client.get('/api/v1/health').is_success and client.get('/').is_success
                except httpx.RequestError:
                    ready = False
                if ready and celery_app.control.ping(timeout=1):
                    break
                time.sleep(0.2)
            else:
                raise RuntimeError('Browser test services did not become ready within 30 seconds.')
        result = subprocess.run(
            ['node', str(WEB / 'node_modules/@playwright/test/cli.js'), 'test', *sys.argv[1:]],
            cwd=WEB, check=False, env=os.environ | {'RAG_MANAGED_BROWSER': '1'},
        )
        return result.returncode


if __name__ == '__main__':
    raise SystemExit(main())
