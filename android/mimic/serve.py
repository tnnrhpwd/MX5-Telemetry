#!/usr/bin/env python3
"""Serve the Android app browser preview without HTTP caching, with live reload.

Usage:
    python android/mimic/serve.py [--port 5051] [--bind 0.0.0.0]

A plain `python -m http.server` lets browsers keep an old mimic.js / mimic.css after
the preview is edited, which looks like the UI update never arrived. This server
serves the same directory with `Cache-Control: no-store`.

It also watches the preview files and the Android design-token sources:
  - edits to index.html / mimic.css / mimic.js / tokens.js reload every open preview;
  - edits to Palette.java or Ui.java re-run extract_tokens.py first, then reload.

Live reload uses Server-Sent Events on `/__livereload`; clients that do not connect
(plain curl, screenshots) are unaffected.
"""

import argparse
import functools
import http.server
import os
import queue
import socketserver
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
JAVA_DIR = os.path.abspath(os.path.join(HERE, '..', 'mx5-remote', 'src', 'main', 'java',
                                        'com', 'mx5', 'remote'))
PALETTE = os.path.join(JAVA_DIR, 'Palette.java')
UI = os.path.join(JAVA_DIR, 'Ui.java')
EXTRACT = os.path.join(HERE, 'extract_tokens.py')

PREVIEW_NAMES = ('index.html', 'mimic.css', 'mimic.js', 'tokens.js', 'live.js')
TOKEN_SOURCES = (PALETTE, UI)

_clients = set()
_clients_lock = threading.Lock()


def watch_paths():
    paths = [os.path.join(HERE, name) for name in PREVIEW_NAMES]
    paths.extend(TOKEN_SOURCES)
    return paths


def snapshot():
    state = {}
    for path in watch_paths():
        try:
            state[path] = os.path.getmtime(path)
        except OSError:
            state[path] = None
    return state


def broadcast(message='reload'):
    with _clients_lock:
        clients = list(_clients)
    for channel in clients:
        channel.put(message)


def refresh_tokens():
    """Regenerate tokens.js after Palette.java / Ui.java changed."""
    try:
        result = subprocess.run([sys.executable, EXTRACT], cwd=HERE,
                                capture_output=True, text=True, timeout=20)
        if result.returncode == 0:
            print('[live] regenerated tokens.js', flush=True)
        else:
            print('[live] extract_tokens failed: %s' % (result.stderr or result.stdout),
                  flush=True)
    except Exception as exc:  # pragma: no cover - reported in the server console
        print('[live] extract_tokens error: %s' % exc, flush=True)


def watcher():
    last = snapshot()
    while True:
        time.sleep(0.35)
        now = snapshot()
        if now == last:
            continue
        java_changed = any(now.get(path) != last.get(path) for path in TOKEN_SOURCES)
        last = now
        if java_changed:
            refresh_tokens()
            # tokens.js was just rewritten; fold that into this same reload.
            last = snapshot()
        broadcast('reload')
        print('[live] change detected, reload sent', flush=True)


class NoCacheHandler(http.server.SimpleHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def end_headers(self):
        self.send_header('Cache-Control', 'no-store, no-cache, must-revalidate, max-age=0')
        self.send_header('Pragma', 'no-cache')
        self.send_header('Expires', '0')
        super().end_headers()

    def do_GET(self):
        route = self.path.split('?', 1)[0]
        if route == '/__livereload':
            self.serve_events()
            return
        super().do_GET()

    def serve_events(self):
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Connection', 'keep-alive')
        self.end_headers()
        channel = queue.Queue()
        with _clients_lock:
            _clients.add(channel)
        try:
            self.wfile.write(b': connected\n\n')
            self.wfile.flush()
            while True:
                try:
                    message = channel.get(timeout=15)
                except queue.Empty:
                    self.wfile.write(b': ping\n\n')
                    self.wfile.flush()
                    continue
                payload = 'event: %s\ndata: %s\n\n' % (message, time.time())
                self.wfile.write(payload.encode('utf-8'))
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            with _clients_lock:
                _clients.discard(channel)

    def log_message(self, fmt, *args):
        print('%s - %s' % (self.address_string(), fmt % args))


class PreviewServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main():
    parser = argparse.ArgumentParser(description='MX5 Android preview server (no-cache + live reload)')
    parser.add_argument('--port', type=int, default=5051)
    parser.add_argument('--bind', default='0.0.0.0')
    args = parser.parse_args()

    handler = functools.partial(NoCacheHandler, directory=HERE)
    threading.Thread(target=watcher, name='preview-watcher', daemon=True).start()
    with PreviewServer((args.bind, args.port), handler) as httpd:
        print('MX5 Android preview: http://%s:%d/ (no-store, live reload)' % (args.bind, args.port),
              flush=True)
        httpd.serve_forever()


if __name__ == '__main__':
    main()
