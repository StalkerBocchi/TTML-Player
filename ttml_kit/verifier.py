from __future__ import annotations

import re
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

from .models import CheckReport, TrackStatus
from .normalizer import count_p_tags

_TRACK_RE = re.compile(r"Track #\s*(\d+)\s+Info\s*-\s*([^\r\n]+)")
_SUB_HANDLER_TYPES = (b"subt", b"sbtl", b"text", b"nmhd", b"meta")


def _iter_boxes(data: bytes, start: int, end: int):
    pos = start
    while pos + 8 <= end:
        size = struct.unpack_from(">I", data, pos)[0]
        btype = data[pos + 4 : pos + 8]
        hdr = 8
        if size == 1:
            if pos + 16 > end:
                break
            size = struct.unpack_from(">Q", data, pos + 8)[0]
            hdr = 16
        elif size == 0:
            size = end - pos
        if size < hdr or pos + size > end:
            break
        yield btype, pos + hdr, pos + size
        pos += size


def _find_box(data: bytes, start: int, end: int, path: tuple[bytes, ...]):
    for btype, s, e in _iter_boxes(data, start, end):
        if btype == path[0]:
            if len(path) == 1:
                return (s, e)
            found = _find_box(data, s, e, path[1:])
            if found:
                return found
    return None


def _read_hdlr_type(data: bytes, trak_start: int, trak_end: int) -> bytes | None:
    hdlr = _find_box(data, trak_start, trak_end, (b"mdia", b"hdlr"))
    if not hdlr or hdlr[1] + 12 > len(data):
        return None
    return data[hdlr[1] + 8 : hdlr[1] + 12]


def _check_stbl_tables(data: bytes, trak_start: int, trak_end: int) -> tuple[bool, str]:
    stbl = _find_box(data, trak_start, trak_end, (b"mdia", b"minf", b"stbl"))
    if not stbl:
        return False, "нет stbl"
    tables = {t for t, _, _ in _iter_boxes(data, stbl[0], stbl[1])}
    has_chunk_offs = (b"stco" in tables) or (b"co64" in tables)
    missing = [k.decode("latin1") for k in (b"stts", b"stsc", b"stsz") if k not in tables]
    if not has_chunk_offs:
        missing.append("stco/co64")
    if missing:
        return False, f"в stbl нет таблиц: {', '.join(missing)}"
    return True, "stbl ок"


def check_stbl_integrity(m4a_path: str | Path) -> tuple[bool, str, str]:
    """Проверяет аудио- и субтитровый/TTML stbl, устойчиво к разным hdlr в MP4Box."""
    data = Path(m4a_path).read_bytes()
    moov = _find_box(data, 0, len(data), (b"moov",))
    if not moov:
        return False, "unknown", "moov не найден"

    audio_codec = "aac/mp4"
    sub_tracks_found = 0
    sub_tracks_ok = 0
    errors: list[str] = []

    for btype, s, e in _iter_boxes(data, moov[0], moov[1]):
        if btype != b"trak":
            continue
        kind = _read_hdlr_type(data, s, e)
        if kind == b"soun":
            stsd = _find_box(data, s, e, (b"mdia", b"minf", b"stbl", b"stsd"))
            if stsd and stsd[1] + 16 <= len(data):
                audio_codec = data[stsd[1] + 12 : stsd[1] + 16].decode("latin1", "replace")
            continue

        # Проверяем явные субтитровые хендлеры; если их нет, смотрим траки с XML/TTML-сигнатурой в stsd
        is_sub_trak = kind in _SUB_HANDLER_TYPES
        if not is_sub_trak:
            stsd = _find_box(data, s, e, (b"mdia", b"minf", b"stbl", b"stsd"))
            if stsd:
                blob = data[stsd[0] : min(stsd[1], stsd[0] + 256)]
                is_sub_trak = any(sig in blob for sig in (b"stpp", b"tx3g", b"wvtt", b"mett"))

        if not is_sub_trak:
            continue

        sub_tracks_found += 1
        ok, detail = _check_stbl_tables(data, s, e)
        kind_name = kind.decode("latin1", "replace") if kind else "unknown"
        if ok:
            sub_tracks_ok += 1
        else:
            errors.append(f"{kind_name}: {detail}")

    if sub_tracks_found == 0:
        return False, audio_codec, "дорожка субтитров/TTML не найдена"
    if sub_tracks_ok == 0:
        return False, audio_codec, "; ".join(errors) or "stbl не прошёл проверку"
    if errors:
        return True, audio_codec, f"stbl ок (предупреждения: {'; '.join(errors)})"
    return True, audio_codec, "stbl ок"


def _resolve_mp4box(mp4box_path: Path) -> str:
    if mp4box_path.is_file():
        return str(mp4box_path)
    return shutil.which("mp4box") or shutil.which("MP4Box") or str(mp4box_path)


def find_subtitle_track_ids(mp4box_path: Path, m4a_path: Path) -> list[int]:
    exe = _resolve_mp4box(mp4box_path)
    proc = subprocess.run(
        [exe, "-info", str(m4a_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    info = f"{proc.stdout}\n{proc.stderr}"
    ids: list[int] = []
    for m in _TRACK_RE.finditer(info):
        if re.search(r"SubTitle|TTML|subt|sbtl|Timed|XML", m.group(2), re.I):
            tid = int(m.group(1))
            if tid not in ids:
                ids.append(tid)
    if not ids:
        ids.append(2)
    return ids


def find_subtitle_track_id(mp4box_path: Path, m4a_path: Path) -> int:
    return find_subtitle_track_ids(mp4box_path, m4a_path)[0]


def _dump_track(exe: str, m4a_path: Path, track_num: int, dump_dir: Path) -> Path | None:
    sub_dir = dump_dir / f"t{track_num}"
    sub_dir.mkdir(parents=True, exist_ok=True)
    dump_target = sub_dir / "sub_dump"

    subprocess.run(
        [exe, "-raw", str(track_num), "-out", str(dump_target), str(m4a_path)],
        capture_output=True,
        check=False,
    )
    candidates = sorted(
        [
            p
            for p in sub_dir.iterdir()
            if p.is_file() and p.suffix.lower() in {".xml", ".ttml", ".srt", ".vtt"}
        ],
        key=lambda p: p.stat().st_size,
        reverse=True,
    )
    return candidates[0] if candidates else None


def verify_container(
    container_path: str | Path,
    *,
    src_ttml_path: str | Path | None = None,
    mp4box_path: Path = Path(r"C:\Program Files\GPAC\mp4box.exe"),
    keep_dump_dir: Path | None = None,
) -> CheckReport:
    path = Path(container_path)
    track_id = path.stem.replace(" [ttml]", "")
    src_p = (
        count_p_tags(Path(src_ttml_path).read_text(encoding="utf-8-sig", errors="replace"))
        if src_ttml_path and Path(src_ttml_path).is_file()
        else 0
    )

    stbl_ok, codec, stbl_msg = check_stbl_integrity(path)
    track_ids = find_subtitle_track_ids(mp4box_path, path)
    exe = _resolve_mp4box(mp4box_path)

    tmp_ctx = (
        tempfile.TemporaryDirectory(prefix="ttml_verify_")
        if keep_dump_dir is None
        else None
    )
    dump_dir = Path(tmp_ctx.name) if tmp_ctx else Path(keep_dump_dir)
    dump_dir.mkdir(parents=True, exist_ok=True)

    try:
        best_track = track_ids[0]
        best_dump: Path | None = None
        best_dst_p = 0

        for tid in track_ids:
            dumped = _dump_track(exe, path, tid, dump_dir)
            if not dumped:
                continue
            xml_text = dumped.read_text(encoding="utf-8-sig", errors="replace")
            p_cnt = count_p_tags(xml_text)
            if best_dump is None or p_cnt > best_dst_p or (
                p_cnt == best_dst_p and dumped.stat().st_size > best_dump.stat().st_size
            ):
                best_track = tid
                best_dump = dumped
                best_dst_p = p_cnt

        if best_dump is None:
            status = TrackStatus.OK if stbl_ok else TrackStatus.FAILED
            msg = (
                f"дамп не выгружен, но {stbl_msg}"
                if stbl_ok
                else f"дамп дорожек {track_ids} не найден ({stbl_msg})"
            )
            return CheckReport(
                track=track_id,
                src_p=src_p,
                dst_p=0,
                sub_track_id=best_track,
                audio_codec=codec,
                stbl_ok=stbl_ok,
                status=status,
                message=msg,
            )

        saved_dump = str(best_dump) if keep_dump_dir is not None else None

        if best_dst_p == 0 and not stbl_ok:
            status = TrackStatus.FAILED
            msg = f"пустой дамп и {stbl_msg}"
        elif src_p > 0 and best_dst_p < src_p:
            status = TrackStatus.FAILED
            msg = f"потеря строк: {src_p} -> {best_dst_p} ({stbl_msg})"
        elif not stbl_ok:
            status = TrackStatus.WARN_P_DIFF
            msg = f"дамп ок ({src_p} -> {best_dst_p}), но {stbl_msg}"
        elif src_p > 0 and best_dst_p != src_p:
            status = TrackStatus.WARN_P_DIFF
            msg = f"расхождение <p: {src_p} -> {best_dst_p} ({stbl_msg})"
        else:
            status = TrackStatus.OK
            msg = f"ok ({stbl_msg})"

        return CheckReport(
            track=track_id,
            src_p=src_p,
            dst_p=best_dst_p,
            sub_track_id=best_track,
            audio_codec=codec,
            stbl_ok=stbl_ok,
            status=status,
            message=msg,
            dump_path=saved_dump,
        )
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()

