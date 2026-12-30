from __future__ import annotations

import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path


@dataclass(slots=True)
class MuxConfig:
    mp4box_path: Path = Path(r"C:\Program Files\GPAC\mp4box.exe")
    ffmpeg_path: Path | None = None
    bitrate_kbps: int = 256
    lang: str = "eng"


def resolve_ffmpeg(explicit: Path | None = None) -> Path:
    if explicit and explicit.is_file():
        return explicit
    found = shutil.which("ffmpeg")
    if not found:
        raise FileNotFoundError("ffmpeg не найден в PATH")
    return Path(found)


def resolve_mp4box(explicit: Path) -> Path:
    if explicit.is_file():
        return explicit
    found = shutil.which("mp4box") or shutil.which("MP4Box")
    if not found:
        raise FileNotFoundError(f"MP4Box не найден: {explicit}")
    return Path(found)


def encode_aac_faststart(
    audio_path: str | Path,
    out_m4a: str | Path,
    *,
    bitrate_kbps: int = 256,
    ffmpeg_path: Path | None = None,
) -> Path:
    exe = resolve_ffmpeg(ffmpeg_path)
    dst = Path(out_m4a)
    dst.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            str(exe),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(audio_path),
            "-map",
            "0:a:0",
            "-vn",
            "-c:a",
            "aac",
            "-b:a",
            f"{bitrate_kbps}k",
            "-movflags",
            "+faststart",
            str(dst),
        ],
        check=True,
    )
    return dst


def mux_aac_ttml(
    audio_source: str | Path,
    ttml_path: str | Path,
    out_container: str | Path,
    config: MuxConfig | None = None,
) -> Path:
    """Перекодирует аудио в AAC и атомарно собирает [ttml].m4a через MP4Box."""
    cfg = config or MuxConfig()
    mp4box = resolve_mp4box(cfg.mp4box_path)
    src_audio = Path(audio_source)
    src_ttml = Path(ttml_path)
    final_out = Path(out_container)
    final_out.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="ttml_mux_") as tmp:
        tmp_dir = Path(tmp)
        aac_tmp = tmp_dir / "audio_aac.m4a"
        mux_tmp = tmp_dir / "output_mux.m4a"

        encode_aac_faststart(
            src_audio,
            aac_tmp,
            bitrate_kbps=cfg.bitrate_kbps,
            ffmpeg_path=cfg.ffmpeg_path,
        )
        subprocess.run(
            [
                str(mp4box),
                "-add",
                f"{aac_tmp}#audio",
                "-add",
                f"{src_ttml}:lang={cfg.lang}",
                "-new",
                str(mux_tmp),
            ],
            check=True,
        )
        mux_tmp.replace(final_out)

    return final_out

