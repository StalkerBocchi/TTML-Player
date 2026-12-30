#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ttml_render.py — karaoke-рендер TTML в отдельном окне.

Питается .ttml или .m4a (дорожку stpp вынимает сам по байтам).
Звук: MCI (Windows), при отказе — ffplay из ffmpeg-билда, иначе сухой режим.

Запуск:
    python ttml_render.py "Ado - Show [ttml].m4a"
Управление: пробел — пауза/играть, <-/-> — перемотка ±5 с, Esc — выход.
"""

import sys
import re
import struct
import ctypes
import shutil
import subprocess
import time as systime
import tkinter as tk
from tkinter import font as tkfont
from xml.etree import ElementTree as ET

# ---------------------------------------------------------------- тайминги
_TIME_RE = re.compile(r'^(?:(\d+):)?(?:(\d+):)?(\d+(?:\.\d+)?)$')

def parse_time(s):
    if s is None:
        return None
    s = s.strip()
    if s.endswith('s'):
        s = s[:-1]
    m = _TIME_RE.match(s)
    if not m:
        return None
    a, b, c = m.groups()
    if b is not None:
        return int(a) * 3600 + int(b) * 60 + float(c)
    if a is not None:
        return int(a) * 60 + float(c)
    return float(c)

def fmt_time(t):
    m = int(t) // 60
    s = t - m * 60
    return f"{m:02d}:{s:05.2f}"

# ------------------------------------------------- извлечение stpp из MP4
def _iter_boxes(data, start, end):
    pos = start
    while pos + 8 <= end:
        size, = struct.unpack_from('>I', data, pos)
        btype = data[pos + 4:pos + 8]
        hdr = 8
        if size == 1:
            size, = struct.unpack_from('>Q', data, pos + 8)
            hdr = 16
        elif size == 0:
            size = end - pos
        if size < hdr:
            break
        yield btype, pos + hdr, pos + size
        pos += size

def _find_box(data, start, end, names):
    for btype, body, bend in _iter_boxes(data, start, end):
        if btype == names[0]:
            if len(names) == 1:
                return (body, bend)
            r = _find_box(data, body, bend, names[1:])
            if r:
                return r
    return None

def _parse_stbl(data, start, end, timescale):
    boxes = {}
    for btype, body, bend in _iter_boxes(data, start, end):
        if btype in (b'stts', b'stsc', b'stsz', b'stco', b'co64'):
            boxes[btype] = (body, bend)
    if not all(k in boxes for k in (b'stts', b'stsc', b'stsz')) or \
       not (b'stco' in boxes or b'co64' in boxes):
        raise ValueError('в stbl нет нужных таблиц')

    # длительности: stts — version/flags(4) + entry_count(4) + пары count/duration
    b, _ = boxes[b'stts']
    cnt, = struct.unpack_from('>I', data, b + 4)
    durs = []
    for i in range(cnt):
        c, d = struct.unpack_from('>II', data, b + 8 + i * 8)
        durs += [d] * c

    # размеры: stsz — version/flags(4) + sample_size(4) + sample_count(4) + таблица
    # ВАЖНО: таблица размеров начинается с b + 12, а не b + 8!
    b, _ = boxes[b'stsz']
    ss, cnt, = struct.unpack_from('>II', data, b + 4)
    if ss:
        sizes = [ss] * cnt
    else:
        sizes = list(struct.unpack_from('>%dI' % cnt, data, b + 12))

    # смещения чанков
    if b'co64' in boxes:
        b, _ = boxes[b'co64']; w = 8
    else:
        b, _ = boxes[b'stco']; w = 4
    cnt, = struct.unpack_from('>I', data, b + 4)
    offs = [struct.unpack_from('>Q' if w == 8 else '>I', data, b + 8 + i * w)[0]
            for i in range(cnt)]

    # сэмплов на чанк
    b, _ = boxes[b'stsc']
    cnt, = struct.unpack_from('>I', data, b + 4)
    entries = [struct.unpack_from('>III', data, b + 8 + i * 12) for i in range(cnt)]

    total = len(sizes)
    meta = []
    si = 0
    for k, (first, spc, _sdi) in enumerate(entries):
        nxt = entries[k + 1][0] if k + 1 < len(entries) else None
        chunks_here = (nxt - first) if nxt else (len(offs) - first + 1)
        ci = first - 1
        for _ in range(max(chunks_here, 1)):
            if ci >= len(offs):
                break
            off = offs[ci]
            for _j in range(spc):
                if si >= total:
                    break
                d = durs[si] if si < len(durs) else 0
                meta.append((off, sizes[si], d))
                off += sizes[si]
                si += 1
            ci += 1
            if si >= total:
                break
        if si >= total:
            break

    t = 0.0
    samples = []
    for off, size, d in meta:
        samples.append((t, bytes(data[off:off + size])))
        t += d / (timescale or 1000)
    return samples

def extract_ttml_samples(path):
    with open(path, 'rb') as f:
        data = f.read()
    moov = _find_box(data, 0, len(data), (b'moov',))
    if not moov:
        raise ValueError('Это не MP4/M4A: не найден moov')
    mstart, mend = moov
    samples, timescale = [], None
    for btype, body, bend in _iter_boxes(data, mstart, mend):
        if btype != b'trak':
            continue
        h = _find_box(data, body, bend, (b'mdia', b'hdlr'))
        if not h or data[h[0] + 8:h[0] + 12] != b'subt':
            continue
        m = _find_box(data, body, bend, (b'mdia', b'mdhd'))
        if m:
            ms = m[0]
            off = 20 if data[ms] else 12
            timescale = struct.unpack_from('>I', data, ms + off)[0]
        stbl = _find_box(data, body, bend, (b'mdia', b'minf', b'stbl'))
        if stbl:
            samples = _parse_stbl(data, stbl[0], stbl[1], timescale)
            break
    return samples, timescale

# ------------------------------------------------------------ разбор TTML
def _strip_ns(xml_text):
    xml_text = re.sub(r'\s+xmlns(:[\w.-]+)?\s*=\s*"[^"]*"', '', xml_text)
    xml_text = re.sub(r'\s+xmlns(:[\w.-]+)?\s*=\s*\'[^\']*\'', '', xml_text)
    xml_text = re.sub(r'<(/?)([\w.-]+):([\w.-]+)', r'<\1\3', xml_text)
    xml_text = re.sub(r'([\w.-]+):([\w.-]+)=', r'\2=', xml_text)
    return xml_text

def _decode(s):
    return (s.replace('&amp;', '&').replace('&lt;', '<').replace('&gt;', '>')
             .replace('&apos;', "'").replace('&quot;', '"').replace('&#39;', "'"))

def _plain(s):
    return re.sub(r'\s+', ' ', _decode(re.sub(r'<[^>]+>', '', s))).strip()

def _norm_text(s):
    return re.sub(r'\s+', ' ', _decode(s)).strip()

def _channel_of(roles, parent):
    if 'x-bg' in roles: return 'bg'
    if 'x-translation' in roles: return 'translation'
    if 'x-roman' in roles: return 'roman'
    return parent

def _walk_et(el, ch, fb_b, fb_e, out):
    a = {k.split('}')[-1]: v for k, v in el.attrib.items()}
    ch = _channel_of((a.get('role') or '').split(), ch)
    b = parse_time(a.get('begin')) or fb_b
    e = parse_time(a.get('end')) or fb_e or b
    txt = _norm_text(el.text or '')
    if txt:
        out.append({'ch': ch, 'begin': b or 0.0, 'end': e or b or 0.0, 'text': txt})
    for c in el:
        _walk_et(c, ch, b, e, out)
        tail = _norm_text(c.tail or '')
        if tail:
            out.append({'ch': ch, 'begin': b or 0.0, 'end': e or b or 0.0, 'text': tail})

def parse_doc_et(doc):
    """ElementTree со снятыми namespace. Возвращает (main, roman, transl) или None."""
    try:
        root = ET.fromstring(_strip_ns(doc))
    except ET.ParseError:
        return None
    main, roman, transl = [], [], []
    for p in root.iter():
        if p.tag.split('}')[-1] != 'p':
            continue
        a = {k.split('}')[-1]: v for k, v in p.attrib.items()}
        roles = (a.get('role') or '').split()
        begin = parse_time(a.get('begin')) or 0.0
        end = parse_time(a.get('end')) or begin
        words = []
        _walk_et(p, 'main', begin, end, words)
        if 'x-translation' in roles:
            transl.append({'begin': begin, 'end': end,
                           'text': ' '.join(w['text'] for w in words)})
        elif 'x-roman' in roles:
            roman.append({'begin': begin, 'end': end,
                          'text': ' '.join(w['text'] for w in words)})
        else:
            bgw = [w for w in words if w['ch'] == 'bg']
            mw = [w for w in words if w['ch'] == 'main']
            if mw or bgw:
                main.append({'begin': begin, 'end': end, 'words': mw, 'bg': bgw})
    return main, roman, transl

_TAG_RE = re.compile(r'<[^>]+>')
_P_RE = re.compile(r'<(?:[\w.:-]+:)?p\b([^>]*)>(.*?)</(?:[\w.:-]+:)?p>', re.S)
_SPAN_RE = re.compile(r'<(?:[\w.:-]+:)?span\b([^>]*)>(.*?)</(?:[\w.:-]+:)?span>', re.S)

def _get_attr(attrs, name):
    m = re.search(r'(?:[\w.:-]+:)?%s="([^"]*)"' % name, attrs)
    return m.group(1) if m else None

def _emit_words(content, ch, fb_b, fb_e, out):
    pos = 0
    for m in _SPAN_RE.finditer(content):
        seg = _plain(content[pos:m.start()])
        if seg:
            out.append({'ch': ch, 'begin': fb_b or 0.0, 'end': fb_e or fb_b or 0.0, 'text': seg})
        a = m.group(1)
        nch = _channel_of((_get_attr(a, 'role') or '').split(), ch)
        b = parse_time(_get_attr(a, 'begin')) or fb_b
        e = parse_time(_get_attr(a, 'end')) or fb_e or b
        inner = m.group(2)
        if _SPAN_RE.search(inner):
            _emit_words(inner, nch, b, e, out)
        else:
            txt = _plain(inner)
            if txt:
                out.append({'ch': nch, 'begin': b or 0.0, 'end': e or b or 0.0, 'text': txt})
        pos = m.end()
    seg = _plain(content[pos:])
    if seg:
        out.append({'ch': ch, 'begin': fb_b or 0.0, 'end': fb_e or fb_b or 0.0, 'text': seg})

def parse_doc_regex(doc):
    main, roman, transl = [], [], []
    for m in _P_RE.finditer(doc):
        a = m.group(1)
        r = (_get_attr(a, 'role') or '').split()
        begin = parse_time(_get_attr(a, 'begin')) or 0.0
        end = parse_time(_get_attr(a, 'end')) or begin
        words = []
        _emit_words(m.group(2), _channel_of(r, 'main'), begin, end, words)
        if 'x-translation' in r:
            transl.append({'begin': begin, 'end': end,
                           'text': ' '.join(w['text'] for w in words)})
        elif 'x-roman' in r:
            roman.append({'begin': begin, 'end': end,
                          'text': ' '.join(w['text'] for w in words)})
        else:
            bgw = [w for w in words if w['ch'] == 'bg']
            mw = [w for w in words if w['ch'] == 'main']
            if mw or bgw:
                main.append({'begin': begin, 'end': end, 'words': mw, 'bg': bgw})
    return main, roman, transl

def _dedup(items, key):
    seen, out = set(), []
    for it in items:
        k = key(it)
        if k in seen:
            continue
        seen.add(k)
        out.append(it)
    return out

def parse_ttml_docs(docs):
    main, roman, transl = [], [], []
    for doc in docs:
        r = parse_doc_et(doc)
        if r is None:
            r = parse_doc_regex(doc)
        main += r[0]; roman += r[1]; transl += r[2]

    main = _dedup(main, lambda l: (l['begin'], l['end'],
        tuple((w['text'], w['begin'], w['end']) for w in l['words'])))
    roman = _dedup(roman, lambda l: (l['begin'], l['end'], l['text']))
    transl = _dedup(transl, lambda l: (l['begin'], l['end'], l['text']))
    main.sort(key=lambda l: l['begin'])
    roman.sort(key=lambda l: l['begin'])
    transl.sort(key=lambda l: l['begin'])

    for ln in main:
        ln['roman'] = None
        ln['translation'] = None
    for pool, key in ((roman, 'roman'), (transl, 'translation')):
        for cand in pool:
            best, best_ov = None, 0.0
            for ln in main:
                ov = min(ln['end'], cand['end']) - max(ln['begin'], cand['begin'])
                if ov > best_ov:
                    best, best_ov = ln, ov
            if best is not None:
                best[key] = cand['text']
    return main

def load_lines(path):
    if path.lower().endswith(('.m4a', '.mp4')):
        samples, ts = extract_ttml_samples(path)
        if not samples:
            raise ValueError('Дорожка stpp/ttml не найдена в ' + path)
        docs = [b.decode('utf-8', 'replace') for _, b in samples]
        return parse_ttml_docs(docs), samples, ts
    with open(path, 'r', encoding='utf-8-sig') as f:
        return parse_ttml_docs([f.read()]), None, None

# ------------------------------------------------------------------- звук
class MciPlayer:
    def __init__(self, path):
        self.alias = 'ttmlsnd'
        self.ok = False
        self.length = 0.0
        try:
            self.win = ctypes.windll.winmm
            r = self.win.mciSendStringW('open "%s" alias %s' % (path, self.alias), None, 0, 0)
            self.ok = (r == 0)
            if self.ok:
                buf = ctypes.create_unicode_buffer(64)
                self.win.mciSendStringW('status %s length' % self.alias, buf, 64, 0)
                try:
                    self.length = int(buf.value or 0) / 1000.0
                except ValueError:
                    pass
        except Exception:
            self.ok = False

    def play(self):
        if self.ok: self.win.mciSendStringW('play %s' % self.alias, None, 0, 0)
    def pause(self):
        if self.ok: self.win.mciSendStringW('pause %s' % self.alias, None, 0, 0)
    def position(self):
        if not self.ok: return None
        buf = ctypes.create_unicode_buffer(64)
        if self.win.mciSendStringW('status %s position' % self.alias, buf, 64, 0) != 0:
            return None
        try: return int(buf.value) / 1000.0
        except ValueError: return None
    def seek(self, sec):
        if self.ok:
            self.win.mciSendStringW('play %s from %d' % (self.alias, max(0, int(sec * 1000))), None, 0, 0)
    def close(self):
        if self.ok: self.win.mciSendStringW('close %s' % self.alias, None, 0, 0)

class FfplayPlayer:
    """Резервный звук через ffplay. Часы у рендера свои (t_base + monotonic)."""
    def __init__(self, path):
        self.path = path
        self.exe = shutil.which('ffplay')
        self.proc = None
        self.ok = self.exe is not None
        self.pos = 0.0
        self._playing = False

    def _kill(self):
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.kill(); self.proc.wait()
            except Exception:
                pass
        self.proc = None

    def _spawn(self, sec):
        self._kill()
        if not self.ok:
            return
        flags = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, 'CREATE_NO_WINDOW') else 0
        self.proc = subprocess.Popen(
            [self.exe, '-nodisp', '-autoexit', '-loglevel', 'quiet',
             '-ss', '%.3f' % max(0.0, sec), self.path],
            stdin=subprocess.DEVNULL, creationflags=flags)

    def play(self):
        self._spawn(self.pos)
        self._playing = True

    def pause(self):
        self._kill()
        self._playing = False

    def seek(self, sec):
        self.pos = sec
        if self._playing:
            self._spawn(sec)

    def close(self):
        self._kill()

# ------------------------------------------------------------------ рендер
def lerp_color(c1, c2, f):
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return '#%02x%02x%02x' % tuple(int(a[i] + (b[i] - a[i]) * f) for i in range(3))

BG, UNSUNG, SUNG, INACT = '#0e0e12', '#3f4048', '#f4f4f8', '#56565f'
ROMAN_C, TRANS_C, BGC_C = '#9aa0a6', '#7fa8d9', '#6c7a89'

class Karaoke:
    LINE_H = 46

    def __init__(self, root, lines, audio_path=None):
        self.root = root
        self.lines = lines
        self.W, self.H = 960, 640
        root.title('TTML Karaoke — Алиса-рендер')
        root.configure(bg=BG)
        self.canvas = tk.Canvas(root, width=self.W, height=self.H, bg=BG, highlightthickness=0)
        self.canvas.pack(fill='both', expand=True)

        self.f_main = tkfont.Font(family='Segoe UI', size=26, weight='bold')
        self.f_inact = tkfont.Font(family='Segoe UI', size=20)
        self.f_small = tkfont.Font(family='Segoe UI', size=13)
        self.f_status = tkfont.Font(family='Consolas', size=11)

        self.audio = None
        if audio_path:
            mci = MciPlayer(audio_path)
            if mci.ok:
                self.audio = mci
            else:
                ff = FfplayPlayer(audio_path)
                if ff.ok:
                    self.audio = ff

        self.playing = False
        self.t0 = 0.0
        self.t_base = 0.0
        self.duration = max((l['end'] for l in self.lines), default=0.0)
        if isinstance(self.audio, MciPlayer) and self.audio.length > 0:
            self.duration = max(self.duration, self.audio.length)

        root.bind('<space>', self.toggle)
        root.bind('<Left>', lambda e: self.seek(-5))
        root.bind('<Right>', lambda e: self.seek(+5))
        root.bind('<Escape>', lambda e: self.quit())
        root.protocol('WM_DELETE_WINDOW', self.quit)
        self.tick()

    def time(self):
        if isinstance(self.audio, MciPlayer):
            p = self.audio.position()
            if p is not None:
                return p
        if self.playing:
            return self.t_base + (systime.monotonic() - self.t0)
        return self.t_base

    def toggle(self, _e=None):
        if self.playing:
            self.t_base = self.time()
            self.playing = False
            if self.audio:
                self.audio.pause()
        else:
            self.t0 = systime.monotonic()
            self.playing = True
            if self.audio:
                self.audio.pos = self.t_base
                self.audio.play()

    def seek(self, dt):
        t = max(0.0, self.time() + dt)
        self.t0 = systime.monotonic()
        self.t_base = t
        if self.audio:
            self.audio.pos = t
            self.audio.seek(t)

    def quit(self):
        if self.audio:
            try: self.audio.close()
            except Exception: pass
        self.root.destroy()

    def active_index(self, t):
        for i, ln in enumerate(self.lines):
            if ln['begin'] - 0.001 <= t < ln['end'] + 0.001:
                return i
        for i, ln in enumerate(self.lines):
            if ln['begin'] > t:
                return i
        return len(self.lines) - 1 if self.lines else 0

    def draw_karaoke(self, x, y, words, t, font, sung, unsung):
        total = sum(font.measure(w['text'] + ' ') for w in words)
        cx = x - total / 2.0
        for w in words:
            wd = font.measure(w['text'] + ' ')
            if t >= w['end']:
                color = sung
            elif t <= w['begin']:
                color = unsung
            else:
                f = (t - w['begin']) / max(w['end'] - w['begin'], 1e-6)
                color = lerp_color(unsung, sung, f)
            self.canvas.create_text(cx, y, text=w['text'], font=font, fill=color, anchor='nw')
            cx += wd

    def draw(self):
        self.canvas.delete('all')
        if not self.lines:
            self.canvas.create_text(self.W / 2, self.H / 2,
                text='Строк не найдено — см. диагностику в консоли',
                font=self.f_inact, fill=INACT)
            return
        t = self.time()
        idx = self.active_index(t)
        y_active = self.H * 0.55
        ln = self.lines[idx]
        prog = ((t - ln['begin']) / (ln['end'] - ln['begin'])
                if ln['end'] > ln['begin'] and ln['begin'] <= t < ln['end'] else 0.0)
        y_active -= prog * self.LINE_H

        for j in range(max(0, idx - 3), min(len(self.lines), idx + 4)):
            d = abs(j - idx)
            yy = y_active + (j - idx) * self.LINE_H
            L = self.lines[j]
            text = ' '.join(w['text'] for w in L['words']) if L['words'] else ''
            if j == idx:
                if L['words']:
                    self.draw_karaoke(self.W / 2, yy - 16, L['words'], t, self.f_main, SUNG, UNSUNG)
            else:
                dim = lerp_color(BG, INACT, 0.35 + 0.65 * max(0.0, 1.0 - d * 0.25))
                self.canvas.create_text(self.W / 2, yy, text=text, font=self.f_inact, fill=dim)

        if ln.get('roman'):
            self.canvas.create_text(self.W / 2, y_active - 46, text=ln['roman'], font=self.f_small, fill=ROMAN_C)
        if ln.get('translation'):
            self.canvas.create_text(self.W / 2, y_active + 44, text=ln['translation'], font=self.f_small, fill=TRANS_C)
        if ln.get('bg'):
            self.canvas.create_text(self.W / 2, y_active + 68,
                text=' '.join(w['text'] for w in ln['bg']), font=self.f_small, fill=BGC_C)

        cur = fmt_time(min(t, self.duration or t))
        tot = fmt_time(self.duration) if self.duration else '--:--'
        if isinstance(self.audio, MciPlayer):
            mode = 'звук (MCI)'
        elif isinstance(self.audio, FfplayPlayer):
            mode = 'звук (ffplay)'
        else:
            mode = 'сухой режим'
        state = 'играет' if self.playing else 'пауза'
        self.canvas.create_text(12, self.H - 20,
            text=f"{cur} / {tot}   [{mode}, {state}]   пробел: пауза  <-/->: ±5с  Esc: выход",
            font=self.f_status, fill='#5a5a64', anchor='nw')

    def tick(self):
        self.draw()
        self.root.after(33, self.tick)

# -------------------------------------------------------------------- main
def main():
    args = sys.argv[1:]
    audio = None
    if '--audio' in args:
        i = args.index('--audio')
        audio = args[i + 1]
        del args[i:i + 2]
    if not args:
        print(__doc__)
        return
    src = args[0]
    lines, samples, ts = load_lines(src)
    if audio is None and samples is not None:
        audio = src

    n_words = sum(len(l['words']) for l in lines)
    n_bg = sum(len(l['bg']) for l in lines)
    roman_cnt = sum(1 for l in lines if l.get('roman'))
    trans_cnt = sum(1 for l in lines if l.get('translation'))
    print('Источник: %s' % src)
    if samples is not None:
        print('Дорожка stpp: %d сэмплов, timescale %s' % (len(samples), ts))
    print('Строк (main): %d | bg-фрагментов: %d | слов с таймингами: %d'
          % (len(lines), n_bg, n_words))
    print('Романизация: %d строк | Перевод: %d строк' % (roman_cnt, trans_cnt))

    if not lines:
        blob = '\n'.join(b.decode('utf-8', 'replace') for _, b in samples) if samples \
            else open(src, encoding='utf-8-sig').read()
        print('Диагностика: "<p" в содержимом: %d, "begin=": %d' % (blob.count('<p'), blob.count('begin=')))
        try:
            with open('debug_sample0.xml', 'w', encoding='utf-8') as f:
                f.write((samples[0][1].decode('utf-8', 'replace') if samples else blob)[:4000])
            print('Первый сэмпл сохранён в debug_sample0.xml')
        except Exception:
            pass
        return

    root = tk.Tk()
    Karaoke(root, lines, audio)
    root.mainloop()

if __name__ == '__main__':
    main()

