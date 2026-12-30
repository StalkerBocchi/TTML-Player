from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

_TIME_RE = re.compile(r"^(?:(\d+):)?(?:(\d+):)?(\d+(?:\.\d+)?)(?:s)?$")
_ATTR_TIME_RE = re.compile(
    r'((?:[\w.-]+:)?(?:begin|end))="([^"]+)"((?:\s|/>|>)|$)'
)
_P_TAG_RE = re.compile(r"<p(?:\s|>|/)")


def parse_time(value: str | None) -> float | None:
    if value is None:
        return None
    m = _TIME_RE.match(value.strip())
    if not m:
        return None
    hours, minutes, seconds = m.groups()
    if minutes is not None:
        return int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    if hours is not None:
        return int(hours) * 60 + float(seconds)
    return float(seconds)


def fmt_hhmmss(seconds: float) -> str:
    hours = int(seconds) // 3600
    minutes = (int(seconds) % 3600) // 60
    rem = seconds - hours * 3600 - minutes * 60
    return f"{hours:02d}:{minutes:02d}:{rem:06.3f}"


def normalize_xml_times(xml_text: str) -> str:
    def _repl(match: re.Match[str]) -> str:
        attr, val, tail = match.group(1), match.group(2), match.group(3)
        parsed = parse_time(val)
        return f'{attr}="{fmt_hhmmss(parsed)}"{tail}' if parsed is not None else match.group(0)

    return _ATTR_TIME_RE.sub(_repl, xml_text)


def count_p_tags(xml_text: str) -> int:
    return len(_P_TAG_RE.findall(xml_text))


def normalize_ttml_file(
    src_path: str | Path,
    out_path: str | Path,
    *,
    legacy_script: str | Path | None = None,
) -> tuple[Path, int, bool]:
    """Нормализует TTML и возвращает (out_path, p_count, changed)."""
    src = Path(src_path)
    dst = Path(out_path)
    dst.parent.mkdir(parents=True, exist_ok=True)

    # Защита от двойной нормализации *_normalized_normalized.ttml
    if src.stem.endswith("_normalized"):
        raw = src.read_text(encoding="utf-8-sig")
        if dst != src:
            dst.write_text(raw, encoding="utf-8")
        return dst, count_p_tags(raw), False

    if legacy_script and Path(legacy_script).is_file():
        subprocess.run(
            [sys.executable, str(legacy_script), "--in", str(src), "--out", str(dst)],
            check=True,
        )
        normalized = dst.read_text(encoding="utf-8-sig")
        original = src.read_text(encoding="utf-8-sig")
        return dst, count_p_tags(normalized), normalized != original

    original = src.read_text(encoding="utf-8-sig")
    normalized = normalize_xml_times(original)
    dst.write_text(normalized, encoding="utf-8")
    return dst, count_p_tags(normalized), normalized != original

