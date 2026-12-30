from __future__ import annotations

import argparse
import json
import os
import re
import struct
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from xml.etree import ElementTree as ET

from .models import TrackManifest

TTM = "{http://www.w3.org/ns/ttml#metadata}"


def _boxes(data: bytes, start: int, end: int):
    off = start
    while off + 8 <= end:
        size = struct.unpack(">I", data[off : off + 4])[0]
        btype = data[off + 4 : off + 8]
        hdr = 8
        if size == 1:
            if off + 16 > end:
                break
            size = struct.unpack(">Q", data[off + 8 : off + 16])[0]
            hdr = 16
        elif size == 0:
            size = end - off
        if size < hdr or off + size > end:
            break
        yield btype, off + hdr, off + size
        off += size


def _find(data: bytes, start: int, end: int, types: tuple[bytes, ...]):
    for btype, s, e in _boxes(data, start, end):
        if btype in types:
            return btype, s, e
    return None


def parse_meta(path: Path) -> dict:
    out = {"title": None, "artist": None, "album": None, "cover": None}
    try:
        data = path.read_bytes()
    except OSError:
        return out
    moov = _find(data, 0, len(data), (b"moov",))
    if not moov:
        return out
    for btype, s, e in _boxes(data, moov[1], moov[2]):
        if btype != b"udta":
            continue
        meta = _find(data, s, e, (b"meta",))
        if not meta:
            continue
        ilst = _find(data, meta[1] + 4, meta[2], (b"ilst",))
        if not ilst:
            continue
        names = {
            b"\xa9nam": "title",
            b"\xa9ART": "artist",
            b"aART": "artist",
            b"\xa9alb": "album",
            b"covr": "cover",
        }
        for t, s2, e2 in _boxes(data, ilst[1], ilst[2]):
            key = names.get(t)
            if not key:
                continue
            d = _find(data, s2, e2, (b"data",))
            if not d:
                continue
            payload = data[d[1] + 8 : d[2]]
            if not payload:
                continue
            out[key] = payload if key == "cover" else payload.decode("utf-8", "replace").strip()
    return out


def _time_of(s: str | None) -> float | None:
    if not s:
        return None
    m = re.match(r"^(?:(\d+):)?(?:(\d+):)?(\d+(?:\.\d+)?)(?:s)?$", s.strip())
    if not m:
        return None
    a, b, c = m.groups()
    if b is not None:
        return int(a) * 3600 + int(b) * 60 + float(c)
    if a is not None:
        return int(a) * 60 + float(c)
    return float(c)


def _lname(t: str) -> str:
    return t.rsplit("}", 1)[-1]


def _attr(el, name: str) -> str | None:
    return el.get(name) or el.get(TTM + name)


def _role(el) -> str:
    r = _attr(el, "role")
    return r.split()[0] if r else ""


def parse_ttml(xml_text: str) -> tuple[list[dict], list[str]]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return [], []
    mains, romans, trans = [], [], []
    for p in root.iter():
        if _lname(p.tag) != "p":
            continue
        b = _time_of(p.get("begin"))
        e = _time_of(p.get("end"))
        if b is None:
            continue
        if e is None:
            e = b + 4.0
        r = _role(p)
        agent = _attr(p, "agent") or ""
        text = "".join(p.itertext()).strip()
        if not text:
            continue
        entry = {"b": b, "e": e, "agent": agent, "text": text, "w": [], "bg": []}
        if "roman" in r:
            romans.append(entry)
            continue
        if "translation" in r:
            trans.append(entry)
            continue
        for sp in list(p):
            if _lname(sp.tag) != "span":
                continue
            sr = _role(sp)
            sb = _time_of(sp.get("begin"))
            se = _time_of(sp.get("end"))
            st = "".join(sp.itertext()).strip()
            if not st:
                continue
            if "bg" in sr:
                entry["bg"].append({"t": st, "b": sb or b, "e": se or e})
            elif "roman" in sr:
                romans.append({"b": sb or b, "e": se or e, "text": st})
            elif "translation" in sr:
                trans.append({"b": sb or b, "e": se or e, "text": st})
            else:
                entry["w"].append({"t": st, "b": sb or b, "e": se or e})
        if not entry["w"]:
            entry["w"] = [{"t": text, "b": b, "e": e}]
        mains.append(entry)
    mains.sort(key=lambda x: x["b"])

    def best_of(pool, m):
        best, bo = None, 0.0
        for rr in pool:
            o = min(m["e"], rr["e"]) - max(m["b"], rr["b"])
            need = 0.5 * min(m["e"] - m["b"], rr["e"] - rr["b"])
            if o > bo and o >= need and rr.get("text"):
                bo, best = o, rr["text"]
        return best

    agents: list[str] = []
    for m in mains:
        m["roman"] = best_of(romans, m)
        m["trans"] = best_of(trans, m)
        if m["agent"] and m["agent"] not in agents:
            agents.append(m["agent"])
        m.pop("text", None)
    for m in mains:
        m["side"] = ("l" if agents.index(m["agent"]) % 2 == 0 else "r") if m["agent"] in agents else ""
    return mains, agents


def main() -> int:
    ap = argparse.ArgumentParser(description="Локальный сервер TTML-плеера по build_manifest.json")
    ap.add_argument("--manifest", default="build_manifest.json")
    ap.add_argument("--html", default="index_2.html")
    ap.add_argument("--port", type=int, default=8562)
    args = ap.parse_args()

    here = Path(__file__).resolve().parent.parent
    manifest_path = Path(args.manifest).resolve()
    html_path = (here / args.html) if not Path(args.html).is_absolute() else Path(args.html)

    items = TrackManifest.load_manifest(manifest_path)

    def track_payload(n: int) -> dict:
        it = items[n]
        container = Path(it.container_path)
        meta = parse_meta(container) if container.is_file() else {}
        ttml_path = Path(it.normalized_ttml_path or it.ttml_source_path or "")
        lines, agents = [], []
        note = None
        if ttml_path.is_file():
            lines, agents = parse_ttml(ttml_path.read_text(encoding="utf-8-sig", errors="replace"))
        else:
            note = "TTML-файл из манифеста не найден"
        if it.report.status.value == "warn_p_diff":
            note = f"Внимание: {it.report.message}"
        dur = max((l["e"] for l in lines), default=0.0)
        return {
            "n": n,
            "name": container.name,
            "title": meta.get("title") or it.title,
            "artist": meta.get("artist"),
            "album": meta.get("album"),
            "hasCover": bool(meta.get("cover")),
            "dur": dur,
            "lines": lines,
            "agents": agents,
            "status": it.report.status.value,
            "note": note,
        }

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send_bytes(self, code: int, ctype: str, body: bytes, extra: dict | None = None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, obj):
            self.send_bytes(
                200,
                "application/json; charset=utf-8",
                json.dumps(obj, ensure_ascii=False).encode("utf-8"),
            )

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            q = urllib.parse.parse_qs(u.query)
            n = int(q.get("n", ["0"])[0])
            if u.path in ("/", "/шшшindex.html"):
                self.send_bytes(200, "text/html; charset=utf-8", html_path.read_bytes())
            elif u.path == "/api/playlist":
                self.send_json([
                    {
                        "n": i,
                        "name": f"{it.title} [{it.report.status.value} {it.report.src_p}->{it.report.dst_p}]",
                    }
                    for i, it in enumerate(items)
                ])
            elif u.path == "/api/track":
                if not (0 <= n < len(items)):
                    self.send_bytes(404, "text/plain", b"no track")
                    return
                self.send_json(track_payload(n))
            elif u.path == "/audio":
                self.stream_audio(n)
            elif u.path == "/cover":
                self.send_cover(n)
            else:
                self.send_bytes(404, "text/plain", b"not found")

        def stream_audio(self, n: int):
            if not (0 <= n < len(items)):
                self.send_bytes(404, "text/plain", b"no track")
                return
            path = Path(items[n].container_path)
            size = path.stat().st_size
            start, end, code = 0, size - 1, 200
            rng = self.headers.get("Range")
            if rng:
                m = re.match(r"bytes=(\d*)-(\d*)", rng)
                if m and (m.group(1) or m.group(2)):
                    if m.group(1):
                        start = int(m.group(1))
                    if m.group(2):
                        end = int(m.group(2))
                    end = min(end, size - 1)
                    code = 206
            length = end - start + 1
            self.send_response(code)
            self.send_header("Content-Type", "audio/mp4")
            self.send_header("Content-Length", str(length))
            self.send_header("Accept-Ranges", "bytes")
            if code == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            with path.open("rb") as f:
                f.seek(start)
                rem = length
                while rem > 0:
                    chunk = f.read(min(1 << 16, rem))
                    if not chunk:
                        break
                    try:
                        self.wfile.write(chunk)
                    except (BrokenPipeError, ConnectionResetError):
                        return
                    rem -= len(chunk)

        def send_cover(self, n: int):
            if not (0 <= n < len(items)):
                self.send_bytes(404, "text/plain", b"no cover")
                return
            cov = parse_meta(Path(items[n].container_path)).get("cover")
            if not cov:
                self.send_bytes(404, "text/plain", b"no cover")
                return
            ctype = "image/png" if cov[:4] == b"\x89PNG" else "image/jpeg"
            self.send_bytes(200, ctype, cov)

    srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"Manifest: {manifest_path} ({len(items)} треков)")
    print(f"Открой в браузере: http://127.0.0.1:{args.port}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

