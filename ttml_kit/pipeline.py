from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from .models import CheckReport, TrackManifest, TrackStatus
from .muxer import MuxConfig, mux_aac_ttml
from .normalizer import normalize_ttml_file
from .verifier import verify_container

_AUDIO_EXTS = (".flac", ".m4a")


@dataclass(slots=True)
class PipelineConfig:
    project_dir: Path
    out_dir: Path
    music_test_dir: Path = Path(r"C:\Users\Name\Music\Test")
    manifest_path: Path | None = None
    legacy_normalizer: Path | None = None
    lang: str = "eng"
    bitrate_kbps: int = 256
    mp4box_path: Path = Path(r"C:\Program Files\GPAC\mp4box.exe")

    def resolved_manifest(self) -> Path:
        return self.manifest_path or (self.out_dir / "build_manifest.json")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _clean_base(name: str) -> str:
    stem = Path(name).stem
    stem = stem.replace(" [ttml]", "")
    while stem.endswith("_normalized"):
        stem = stem[: -len("_normalized")]
    return stem


def find_audio_source(base: str, cfg: PipelineConfig) -> Path | None:
    candidates = [
        cfg.project_dir / f"{base}.flac",
        cfg.project_dir / f"{base}.m4a",
        cfg.music_test_dir / f"{base}.flac",
        cfg.music_test_dir / f"{base}.m4a",
        cfg.project_dir / f"{base} [ttml].m4a",
    ]
    for c in candidates:
        if c.is_file():
            return c
    return None


def find_ttml_source(base: str, cfg: PipelineConfig) -> Path | None:
    candidates = [
        cfg.project_dir / f"{base}_normalized.ttml",
        cfg.project_dir / f"{base}.ttml",
        cfg.music_test_dir / f"{base}.ttml",
    ]
    for c in candidates:
        if c.is_file():
            return c
    return None


def build_track(base: str, cfg: PipelineConfig) -> TrackManifest:
    clean = _clean_base(base)
    out_container = cfg.out_dir / f"{clean} [ttml].m4a"
    audio_src = find_audio_source(clean, cfg)
    ttml_src = find_ttml_source(clean, cfg)

    if not audio_src or not ttml_src:
        report = CheckReport(
            track=clean,
            status=TrackStatus.SKIPPED,
            message=f"нет пары: audio={audio_src}, ttml={ttml_src}",
        )
        return TrackManifest(
            track_id=clean,
            title=clean,
            container_path=str(out_container),
            audio_source_path=str(audio_src) if audio_src else None,
            ttml_source_path=str(ttml_src) if ttml_src else None,
            lang=cfg.lang,
            bitrate_kbps=cfg.bitrate_kbps,
            report=report,
        )

    norm_path = cfg.project_dir / f"{clean}_normalized.ttml"
    norm_path, _, _ = normalize_ttml_file(
        ttml_src,
        norm_path,
        legacy_script=cfg.legacy_normalizer,
    )

    mux_aac_ttml(
        audio_src,
        norm_path,
        out_container,
        MuxConfig(
            mp4box_path=cfg.mp4box_path,
            bitrate_kbps=cfg.bitrate_kbps,
            lang=cfg.lang,
        ),
    )

    report = verify_container(
        out_container,
        src_ttml_path=norm_path,
        mp4box_path=cfg.mp4box_path,
    )
    return TrackManifest(
        track_id=clean,
        title=clean,
        container_path=str(out_container),
        audio_source_path=str(audio_src),
        ttml_source_path=str(ttml_src),
        normalized_ttml_path=str(norm_path),
        lang=cfg.lang,
        bitrate_kbps=cfg.bitrate_kbps,
        sha256=_sha256(out_container),
        report=report,
    )


def run_batch(tracks: list[str], cfg: PipelineConfig) -> list[TrackManifest]:
    cfg.out_dir.mkdir(parents=True, exist_ok=True)
    items = [build_track(t, cfg) for t in tracks]
    TrackManifest.save_manifest(cfg.resolved_manifest(), items)
    return items


def verify_batch(manifest_path: Path, cfg: PipelineConfig) -> list[TrackManifest]:
    items = TrackManifest.load_manifest(manifest_path)
    updated: list[TrackManifest] = []
    for item in items:
        container = Path(item.container_path)
        if not container.is_file():
            item.report = CheckReport(
                track=item.track_id,
                status=TrackStatus.FAILED,
                message="контейнер не найден",
            )
        else:
            item.report = verify_container(
                container,
                src_ttml_path=item.normalized_ttml_path or item.ttml_source_path,
                mp4box_path=cfg.mp4box_path,
            )
            item.sha256 = _sha256(container)
        updated.append(item)
    TrackManifest.save_manifest(manifest_path, updated)
    return updated

