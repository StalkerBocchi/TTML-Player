from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

from .models import TrackManifest
from .pipeline import PipelineConfig, run_batch, verify_batch


def _discover_tracks(project_dir: Path) -> list[str]:
    names: set[str] = set()
    for p in project_dir.glob("*.m4a"):
        stem = p.stem.replace(" [ttml]", "")
        if stem:
            names.add(stem)
    for p in project_dir.glob("*_normalized.ttml"):
        stem = p.name[: -len("_normalized.ttml")]
        if stem:
            names.add(stem)
    return sorted(names)


def _build_config(args: argparse.Namespace) -> PipelineConfig:
    project_dir = Path(args.project_dir).resolve()
    out_dir = Path(args.out_dir).resolve() if args.out_dir else project_dir
    legacy = project_dir / "ttml_normalize_2.py"
    return PipelineConfig(
        project_dir=project_dir,
        out_dir=out_dir,
        music_test_dir=Path(args.music_test),
        manifest_path=Path(args.manifest).resolve() if args.manifest else None,
        legacy_normalizer=legacy if legacy.is_file() else None,
        lang=args.lang,
        bitrate_kbps=args.bitrate,
        mp4box_path=Path(args.mp4box),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ttml_kit", description="CLI фреймворка TTML M4A")
    parser.add_argument("--project-dir", default=".")
    parser.add_argument("--out-dir", default="")
    parser.add_argument("--music-test", default=r"$env:USERPROFILE\Music\Test")
    parser.add_argument("--manifest", default="")
    parser.add_argument("--lang", default="eng")
    parser.add_argument("--bitrate", type=int, default=256)
    parser.add_argument("--mp4box", default=r"C:\Program Files\GPAC\mp4box.exe")

    sub = parser.add_subparsers(dest="cmd", required=True)

    p_build = sub.add_parser("build", help="Собрать и проверить контейнеры")
    p_build.add_argument("tracks", nargs="*", help="Имена треков (если пусто — автопоиск)")

    p_verify = sub.add_parser("verify", help="Перепроверить контейнеры из манифеста")
    p_verify.add_argument("tracks", nargs="*")

    sub.add_parser("manifest", help="Показать сводку по manifest.json")
    sub.add_parser("doctor", help="Проверить инструменты и старые артефакты")

    args = parser.parse_args(argv)
    cfg = _build_config(args)

    if args.cmd == "build":
        tracks = args.tracks or _discover_tracks(cfg.project_dir)
        items = run_batch(tracks, cfg)
        for it in items:
            print(f"[{it.report.status.value}] {it.track_id}: {it.report.message}")
        return 1 if any(not it.is_playable for it in items) else 0

    if args.cmd == "verify":
        manifest_path = cfg.resolved_manifest()
        if not manifest_path.is_file():
            print(f"Манифест не найден: {manifest_path}", file=sys.stderr)
            return 2
        items = verify_batch(manifest_path, cfg)
        if args.tracks:
            wanted = set(args.tracks)
            items = [it for it in items if it.track_id in wanted]
        for it in items:
            print(f"[{it.report.status.value}] {it.track_id}: {it.report.message}")
        return 1 if any(not it.is_playable for it in items) else 0

    if args.cmd == "manifest":
        manifest_path = cfg.resolved_manifest()
        if not manifest_path.is_file():
            print(f"Манифест не найден: {manifest_path}", file=sys.stderr)
            return 2
        items = TrackManifest.load_manifest(manifest_path)
        for it in items:
            print(
                f"{it.track_id:24} | {it.report.status.value:12} | "
                f"p={it.report.src_p}->{it.report.dst_p} | {it.container_path}"
            )
        return 0

    if args.cmd == "doctor":
        print(f"ffmpeg : {shutil.which('ffmpeg') or 'MISSING'}")
        print(f"mp4box : {cfg.mp4box_path if cfg.mp4box_path.is_file() else (shutil.which('mp4box') or 'MISSING')}")
        print(f"manifest: {cfg.resolved_manifest()}")
        leftovers = sorted(
            p.name
            for p in cfg.project_dir.iterdir()
            if p.is_file() and (
                "_normalized_normalized" in p.name
                or p.name.startswith("_ttml_dump")
                or "_track" in p.name
            )
        )
        print(f"legacy : {', '.join(leftovers) if leftovers else 'none'}")
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

