"""Isolated archive workers with a fixed, JSON-only operation protocol."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time

_lock = threading.Lock()
_children = set()
_closing = False
OPERATIONS = {'export', 'import_preview', 'import', 'backup', 'scheduled_backup', 'restore'}


def resume():
    global _closing
    with _lock:
        if _children:
            raise RuntimeError('Archive worker is still stopping')
        _closing = False


def close_admission():
    global _closing
    with _lock:
        _closing = True


def terminate():
    with _lock:
        for process in list(_children):
            try:
                process.kill()
            except OSError:
                pass


def run(operation, arguments, database, output):
    if operation not in OPERATIONS:
        raise ValueError('Unknown archive operation')
    with tempfile.TemporaryFile() as request, tempfile.TemporaryFile() as response, tempfile.TemporaryFile() as errors:
        request.write(json.dumps({'operation': operation, 'arguments': arguments,
                                  'database': database, 'output': output}).encode('utf-8'))
        request.seek(0)
        with _lock:
            if _closing:
                raise RuntimeError('Archive workers are shutting down')
            process = subprocess.Popen([sys.executable, str(Path(__file__).resolve())],
                                       stdin=request, stdout=response, stderr=errors)
            _children.add(process)
        try:
            while process.poll() is None:
                time.sleep(.02)
            errors.seek(0)
            response.seek(0)
            if process.returncode:
                raise RuntimeError(errors.read(4096).decode('utf-8', 'replace') or 'Archive job interrupted during shutdown')
            payload = response.read(2 * 1024**2 + 1)
            if len(payload) > 2 * 1024**2:
                raise ValueError('Archive worker response exceeds limit')
            result = json.loads(payload)
            if 'error' in result:
                raise RuntimeError(result['error'])
            return result['result']
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()
            with _lock:
                _children.discard(process)


def main():
    # Do not import the extension __init__ or ComfyUI (and thus torch/CUDA).
    import types
    import importlib
    request = json.load(sys.stdin)
    source = Path(__file__).resolve().parent
    package = types.ModuleType('_prompt_library_worker')
    package.__path__ = [str(source)]
    sys.modules[package.__name__] = package
    folders = types.ModuleType('folder_paths')
    folders.get_user_directory = lambda: str(Path(request['database']).parent.parent)
    folders.get_output_directory = lambda: request['output']
    sys.modules['folder_paths'] = folders
    db = importlib.import_module(package.__name__ + '.db')
    db._db_path = request['database']
    archives = importlib.import_module(package.__name__ + '.archives')
    service = importlib.import_module(package.__name__ + '.service')
    operation, args = request['operation'], request['arguments']
    try:
        if operation == 'export':
            result = archives.export_archive(args['path'], args['selection'])
        elif operation == 'import_preview':
            report = archives.preview_import(args['path'])
            report['upload'] = args['upload']
            result = service.compact_report(report, args['report'])
        elif operation == 'import':
            result = service.report_summary(archives.import_archive(args['path'], args['report']))
        elif operation in ('backup', 'scheduled_backup'):
            result = archives.create_backup(operation == 'scheduled_backup')
        elif operation == 'restore':
            result = archives.restore_backup(args['id'])
        else:
            raise ValueError('Unknown archive operation')
        json.dump({'result': result}, sys.stdout)
    except Exception as exc:
        json.dump({'error': f'{type(exc).__name__}: {exc}'}, sys.stdout)


if __name__ == '__main__':
    main()
