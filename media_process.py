"""Deadline-controlled media helpers; child processes never import ComfyUI."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time

_stopping = threading.Event()
_lock = threading.Lock()
_children = set()
TIMEOUT = 30
OUTPUT_LIMIT = 64 * 1024**2


def resume():
    _stopping.clear()


def stop():
    _stopping.set()
    with _lock:
        children = list(_children)
    for child in children:
        try:
            child.kill()
        except OSError:
            pass


def run(command, timeout=TIMEOUT):
    """Use disk-backed output so a broken decoder cannot grow the parent heap."""
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
        with _lock:
            if _stopping.is_set():
                raise RuntimeError('Media processing stopped')
            child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=output, stderr=errors)
            _children.add(child)
        deadline = time.monotonic() + timeout
        try:
            while child.poll() is None:
                if _stopping.is_set():
                    raise RuntimeError('Media processing stopped')
                if time.monotonic() >= deadline:
                    raise TimeoutError('Media decoding exceeded its deadline')
                if os.fstat(output.fileno()).st_size > OUTPUT_LIMIT or os.fstat(errors.fileno()).st_size > OUTPUT_LIMIT:
                    raise ValueError('Media decoder output exceeds limit')
                time.sleep(0.02)
            if os.fstat(output.fileno()).st_size > OUTPUT_LIMIT:
                raise ValueError('Media decoder output exceeds limit')
            output.seek(0)
            errors.seek(0)
            if child.returncode:
                raise RuntimeError(errors.read(4096).decode('utf-8', 'replace') or 'Media decoder failed')
            return output.read(OUTPUT_LIMIT + 1)
        finally:
            if child.poll() is None:
                child.kill()
            child.wait()
            with _lock:
                _children.discard(child)


def pyav(operation, path):
    return run([sys.executable, str(Path(__file__).resolve()), operation, os.path.abspath(path)])


def _main():
    operation, path = sys.argv[1:]
    if operation in ('image_metadata', 'avif_metadata'):
        import extract
        metadata = extract._read_image_local(path)
        if operation == 'avif_metadata':
            from PIL import Image
            with Image.open(path) as image:
                metadata = {'metadata': metadata, 'animated': getattr(image, 'is_animated', False)}
        sys.stdout.buffer.write(json.dumps(metadata).encode('utf-8'))
        return
    if operation == 'image_frame':
        from PIL import Image, ImageOps
        with Image.open(path) as source:
            image = ImageOps.exif_transpose(source)
            try:
                image.thumbnail((256, 256))
                with image.convert('RGB') as rgb:
                    rgb.save(sys.stdout.buffer, 'JPEG', quality=80)
            finally:
                if image is not source:
                    image.close()
        return
    import av
    with av.open(path) as container:
        if operation == 'metadata':
            result = {str(k).lower(): v for k, v in container.metadata.items()}
            for stream in container.streams:
                for key, value in stream.metadata.items():
                    result.setdefault(str(key).lower(), value)
            sys.stdout.buffer.write(json.dumps(result).encode('utf-8'))
        elif operation == 'frame':
            for frame in container.decode(video=0):
                scale = min(256 / frame.width, 256 / frame.height, 1)
                image = frame.reformat(width=max(1, round(frame.width * scale)),
                                      height=max(1, round(frame.height * scale)), format='rgb24').to_image()
                try:
                    image.save(sys.stdout.buffer, 'JPEG', quality=80)
                finally:
                    image.close()
                return
            raise RuntimeError('No video frames found')
        else:
            raise ValueError('Unknown media operation')


if __name__ == '__main__':
    _main()
