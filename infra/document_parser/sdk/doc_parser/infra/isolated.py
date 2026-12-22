"""Bound a trusted callable's complete process tree and large JSON result."""
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import psutil

from doc_parser.errors import EngineMissing, ParserError
from doc_parser.infra.storage import temporary_directory


def run_isolated(module: str, function: str, payload: dict, *, timeout_s: float,
                 memory_mb: int, result_max_mb: int = 64) -> dict:
    if timeout_s <= 0:
        raise ParserError('TIMEOUT', 'Total parsing deadline reached')
    if memory_mb <= 0 or result_max_mb <= 0:
        raise ValueError('Invalid runtime budget')
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix='worker_', dir=temporary_directory()) as td:
        request, result = Path(td) / 'request.json', Path(td) / 'result.json'
        request.write_text(json.dumps({'module': module, 'function': function, 'payload': payload}), encoding='utf-8')
        env = os.environ.copy()
        env['PYTHONPATH'] = os.pathsep.join(str(Path(p).resolve()) for p in sys.path if p)
        env['PYTHONIOENCODING'] = 'utf-8'
        process = subprocess.Popen(
            [sys.executable, '-B', '-m', 'doc_parser.infra.worker', str(request), str(result)],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env=env, start_new_session=os.name != 'nt',
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0,
        )
        job = None
        monitor = psutil.Process(process.pid)
        descendants = []
        try:
            if os.name == 'nt':
                from doc_parser.infra.windows_job import WindowsJob
                try:
                    job = WindowsJob(process)
                except OSError as exc:
                    raise ParserError('ISOLATION_FAILED', 'Cannot attach parsing worker to a Windows Job') from exc
            process.stdin.write(b'go\n')
            process.stdin.close()
            while process.poll() is None:
                if time.monotonic() - started >= timeout_s:
                    raise ParserError('TIMEOUT', f'Parsing exceeded {timeout_s:g}s')
                try:
                    descendants = monitor.children(recursive=True)
                    rss = sum(p.memory_info().rss for p in [monitor, *descendants] if p.is_running())
                    if rss > memory_mb * 1024 * 1024:
                        raise ParserError('MEMORY_LIMIT', f'Parsing exceeded {memory_mb} MB RSS')
                except psutil.NoSuchProcess:
                    pass
                if result.exists() and result.stat().st_size > result_max_mb * 1024 * 1024:
                    raise ParserError('RESULT_TOO_LARGE', 'Parsed result exceeds output budget')
                try:
                    process.wait(timeout=.025)
                except subprocess.TimeoutExpired:
                    pass
            if not result.is_file():
                raise ParserError('ENGINE_FAILED', f'Parsing worker exited with code {process.returncode}')
            if result.stat().st_size > result_max_mb * 1024 * 1024:
                raise ParserError('RESULT_TOO_LARGE', 'Parsed result exceeds output budget')
            response = json.loads(result.read_text(encoding='utf-8'))
            if not response['ok']:
                if response.get('engine') and response['code'] == 'ENGINE_MISSING':
                    raise EngineMissing(response['engine'])
                raise ParserError(response['code'], response['message'])
            return response['data']
        finally:
            if job:
                job.close()
            elif os.name != 'nt':
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            if process.poll() is None:
                process.kill()
            try:
                process.wait(timeout=2)
            finally:
                # Tracebacks can retain Popen long after wait(); close its OS handle now.
                if os.name == 'nt':
                    process._handle.Close()
            # A signaled Windows handle can precede PID removal. Wait for the
            # worker too, after closing our handle, before returning to callers.
            psutil.wait_procs([monitor, *descendants], timeout=1)
