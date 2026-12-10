import argparse
import os
import socket
import subprocess
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description='Start a local Night Watch API and run the HTTP fixtures')
    parser.add_argument('--only', default='', help='fixture filename substring')
    parser.add_argument('--parallel', default=3, type=int)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    app = subprocess.Popen(
        [sys.executable, '-B', '-m', 'uvicorn', 'main:app', '--host', '127.0.0.1', '--port', str(port),
         '--log-level', 'warning'], cwd=root, env={**os.environ, 'NIGHTBANK_OPENAI': '0'},
    )
    try:
        return subprocess.call(
            [sys.executable, '-B', 'tests/replay.py', f'http://127.0.0.1:{port}',
             '--only', args.only, '--parallel', str(args.parallel)], cwd=root,
        )
    finally:
        app.terminate()
        try:
            app.wait(timeout=10)
        except subprocess.TimeoutExpired:
            app.kill()
            app.wait()


if __name__ == '__main__':
    raise SystemExit(main())
