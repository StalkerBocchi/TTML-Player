#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
server 3.py — локальный сервер для TTML-плеера.

Запуск:
    python server 3.py [порт]        # по умолчанию 8562
Открыть в браузере: http://localhost:8562
"""

import os
import sys
import json
import glob
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

from ttml_render import load_lines, _find_box, _iter_boxes


def playlist_files():
    files = [p for p in sorted(glob.glob(os.path.join(ROOT, '*.m4a')))
             if ' [ttml]' in os.path.basename(p)]
    if not files:
        files = sorted(glob.glob(os.path.join(ROOT, '*.m4a')))
    return files


def extract_meta(path):
    with open(path, 'rb') as f:
        data = f.read()
    out = {'title': None, 'artist': None, 'album': None, 'cover': None}
    moov = _find_box(data, 0, len(data), (b'moov',))
    if not moov:
        return out
    m = _find_box(data, moov[0], moov[1], (b'udta', b'meta'))
    if not m:
        return out
    ilst = _find_box(data, m[0] + 4, m[1], (b'ilst',))
    if not ilst:
        return out
    names = {b'\xa9nam': 'title', b'\xa9ART': 'artist',
             b'aART': 'artist', b'\xa9alb': 'album', b'covr': 'cover'}
    for btype, body, bend in _iter_boxes(data, ilst[0], ilst[1]):
        key = names.get(btype)
        if not key:
            continue
        d = _find_box(data, body, bend, (b'data',))
        if not d:
            continue
        payload = data[d[0] + 8:d[1]]
        if len(payload) <= 8:
            continue
        payload = payload[8:]
        out[key] = payload if key == 'cover' else \
            payload.decode('utf-8', 'replace').strip()
    return out


_cache = {}

def track_json(idx):
    files = playlist_files()
    path = files[idx]
    meta = extract_meta(path)
    if path in _cache:
        return _cache[path]
    try:
        res = load_lines(path)
        if len(res) == 4:
            lines, agents = res[0], res[1]
        elif len(res) == 3:
            lines, agents = res[0], {}
        else:
            lines, agents = res[0], {}
    except Exception as e:
        print('ПУСТО: %s (%s)' % (path, e))
        lines, agents = [], {}

    out = {
        'id': idx,
        'name': os.path.basename(path),
        'title': meta['title'] or os.path.basename(path).replace(' [ttml].m4a', ''),
        'artist': meta['artist'] or '',
        'album': meta['album'] or '',
        'has_cover': bool(meta['cover']),
    }
    L = []
    for ln in lines:
        L.append({
            'begin': ln.get('begin', 0.0),
            'end': ln.get('end', 0.0),
            'agent': ln.get('agent', '') or '',
            'roman': ln.get('roman', '') or '',
            'translation': ln.get('translation', '') or '',
            'words': [{'text': w['text'], 'begin': w['begin'], 'end': w['end']}
                      for w in ln.get('words', [])],
            'bg': [{'text': w['text'], 'begin': w['begin'], 'end': w['end']}
                   for w in ln.get('bg', [])],
        })
    out['lines'] = L
    try:
        out['agents'] = sorted(agents.keys()) if isinstance(agents, dict) else list(agents or [])
    except Exception:
        out['agents'] = []
    _cache[path] = out
    return out


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, code, ctype, body, extra=None):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        route = self.path.split('?')[0]
        if route in ('/', '/index 3.html'):
            with open(os.path.join(ROOT, 'index 3.html'), 'rb') as f:
                self._send(200, 'text/html; charset=utf-8', f.read())
            return
        if route == '/api/playlist':
            files = playlist_files()
            items = []
            for i, p in enumerate(files):
                meta = extract_meta(p)
                items.append({
                    'id': i, 'name': os.path.basename(p),
                    'title': meta['title'] or os.path.basename(p).replace(' [ttml].m4a', ''),
                    'artist': meta['artist'] or '',
                    'has_cover': bool(meta['cover']),
                })
            self._send(200, 'application/json; charset=utf-8',
                       json.dumps(items, ensure_ascii=False).encode('utf-8'))
            return
        if route.startswith('/api/track/'):
            try:
                idx = int(route.rsplit('/', 1)[1])
                body = json.dumps(track_json(idx), ensure_ascii=False).encode('utf-8')
                self._send(200, 'application/json; charset=utf-8', body)
            except Exception as e:
                self._send(404, 'application/json; charset=utf-8',
                           json.dumps({'error': str(e)}).encode('utf-8'))
            return
        if route.startswith('/audio/'):
            try:
                idx = int(route.rsplit('/', 1)[1])
                self._send_file_range(playlist_files()[idx], 'audio/mp4')
            except Exception:
                self._send(404, 'text/plain', b'no file')
            return
        if route.startswith('/cover/'):
            try:
                idx = int(route.rsplit('/', 1)[1])
                meta = extract_meta(playlist_files()[idx])
                if meta['cover']:
                    self._send(200, 'image/jpeg', meta['cover'])
                else:
                    self._send(404, 'text/plain', b'no cover')
            except Exception:
                self._send(404, 'text/plain', b'no cover')
            return
        self._send(404, 'text/plain', b'not found')

    def _send_file_range(self, path, ctype):
        size = os.path.getsize(path)
        rng = self.headers.get('Range')
        start, end = 0, size - 1
        is206 = False
        if rng and rng.startswith('bytes='):
            parts = rng[6:].split('-')
            try:
                if parts[0]:
                    start = int(parts[0])
                if len(parts) > 1 and parts[1]:
                    end = int(parts[1])
            except ValueError:
                start, end = 0, size - 1
            is206 = True
        if start >= size:
            self.send_response(416)
            self.send_header('Content-Range', 'bytes */%d' % size)
            self.end_headers()
            return
        end = min(end, size - 1)
        length = end - start + 1
        self.send_response(206 if is206 else 200)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(length))
        self.send_header('Accept-Ranges', 'bytes')
        if is206:
            self.send_header('Content-Range', 'bytes %d-%d/%d' % (start, end, size))
        self.end_headers()
        with open(path, 'rb') as f:
            f.seek(start)
            remaining = length
            while remaining > 0:
                chunk = f.read(min(65536, remaining))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (ConnectionAbortedError, BrokenPipeError):
                    return
                remaining -= len(chunk)


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8562
    print('Плейлист (%d):' % len(playlist_files()))
    for p in playlist_files():
        print('  ' + os.path.basename(p))
    print('Откройте в браузере: http://localhost:%d' % port)
    ThreadingHTTPServer(('127.0.0.1', port), Handler).serve_forever()


if __name__ == '__main__':
    main()

