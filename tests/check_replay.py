import json
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread

from night_fixture import FIXTURES
from replay import RAW_INVALID_JSON, health, replay, run_raw, strict_json


def signature(payload):
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


def main():
    files = [FIXTURES / 'official' / 'Night_Watch_Night_0.json',
             FIXTURES / 'synthetic' / 'rush-30-no-overspend.json',
             FIXTURES / 'synthetic' / 'duplicate-pending-and-conflict.json',
             FIXTURES / 'synthetic' / 'gap-timeout-and-stale.json',
             FIXTURES / 'synthetic' / 'audit-ledger-multiple-open-holds.json',
             FIXTURES / 'synthetic' / 'audit-features-prior-plus-current.json',
             FIXTURES / 'fault' / 'fault-compile-update.json']
    fixtures = [json.loads(f.read_text(encoding='utf-8')) for f in files]
    expected = {}
    for fixture in fixtures:
        for row in fixture['deliveries']:
            expected[signature(row['event'])] = row['status'], row['body']
    arrivals = defaultdict(list)
    golden_high = Event()
    golden_low = Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, body):
            raw = json.dumps(body, ensure_ascii=False).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            self.reply(200, {'status': 'ok'})

        def do_POST(self):
            try:
                data = strict_json(self.rfile.read(int(self.headers['Content-Length'])))
            except ValueError:
                data = None
            if not isinstance(data, dict):
                self.reply(400, {'error': 'MALFORMED_JSON'})
                return
            session, seq = data.get('session_id'), data.get('seq')
            arrivals[session].append(seq)
            if session == 'S-014' and seq == 4:
                golden_high.set()
                if not golden_low.wait(2):
                    self.reply(500, {'error': 'WAVE_WAS_SERIALIZED'})
                    return
            if session == 'S-014' and seq == 3:
                golden_low.set()
            status, body = expected.get(signature(data), (500, {'error': 'UNEXPECTED_REQUEST'}))
            self.reply(status, body)

    class ReplayStub(ThreadingHTTPServer):
        request_queue_size = 128

    with ReplayStub(('127.0.0.1', 0), Handler) as server:
        server_thread = Thread(target=server.serve_forever, daemon=True)
        server_thread.start()
        base = f'http://127.0.0.1:{server.server_port}'
        try:
            health(base)
            run_raw(base)
            count = sum(replay(base, fixture, token=None)[0] for fixture in fixtures)
            assert golden_high.is_set() and golden_low.is_set()
            assert arrivals['S-014'] == [1, 2, 4, 3, 5, 6, 7], arrivals['S-014']
            print(f'PASS: loopback replay transport, {len(fixtures)} nights, {count} JSON deliveries, {len(RAW_INVALID_JSON)} raw HTTP cases.')
        finally:
            server.shutdown()
            server_thread.join()


if __name__ == '__main__':
    main()
