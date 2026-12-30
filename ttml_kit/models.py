from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any


class TrackStatus(str, Enum):
    """Статус сборки и верификации контейнера."""

    PENDING = "pending"
    OK = "ok"
    WARN_P_DIFF = "warn_p_diff"
    SKIPPED = "skipped"
    FAILED = "failed"


@dataclass(slots=True)
class CheckReport:
    """Результат проверки дорожки субтитров и контейнера MP4/M4A."""

    track: str
    src_p: int = 0
    dst_p: int = 0
    sub_track_id: int | None = None
    audio_codec: str = "unknown"
    stbl_ok: bool = False
    status: TrackStatus = TrackStatus.PENDING
    message: str = ""
    dump_path: str | None = None

    @property
    def delta_p(self) -> int:
        return self.dst_p - self.src_p

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["status"] = self.status.value
        data["delta_p"] = self.delta_p
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CheckReport:
        raw_status = data.get("status", TrackStatus.PENDING.value)
        status = (
            raw_status
            if isinstance(raw_status, TrackStatus)
            else TrackStatus(str(raw_status))
        )
        return cls(
            track=str(data["track"]),
            src_p=int(data.get("src_p", 0)),
            dst_p=int(data.get("dst_p", 0)),
            sub_track_id=(
                int(data["sub_track_id"])
                if data.get("sub_track_id") is not None
                else None
            ),
            audio_codec=str(data.get("audio_codec", "unknown")),
            stbl_ok=bool(data.get("stbl_ok", False)),
            status=status,
            message=str(data.get("message", "")),
            dump_path=data.get("dump_path"),
        )


@dataclass(slots=True)
class TrackManifest:
    """Единая запись о треке для пайплайна, веб-сервера и плеера."""

    track_id: str
    title: str
    container_path: str
    audio_source_path: str | None = None
    ttml_source_path: str | None = None
    normalized_ttml_path: str | None = None
    lang: str = "eng"
    bitrate_kbps: int = 256
    duration_sec: float | None = None
    sha256: str | None = None
    has_cover: bool = False
    report: CheckReport = field(default_factory=lambda: CheckReport(track=""))

    def __post_init__(self) -> None:
        if not self.report.track:
            self.report.track = self.track_id

    @property
    def is_playable(self) -> bool:
        return self.report.status in (TrackStatus.OK, TrackStatus.WARN_P_DIFF)

    def to_dict(self) -> dict[str, Any]:
        return {
            "track_id": self.track_id,
            "title": self.title,
            "container_path": self.container_path,
            "audio_source_path": self.audio_source_path,
            "ttml_source_path": self.ttml_source_path,
            "normalized_ttml_path": self.normalized_ttml_path,
            "lang": self.lang,
            "bitrate_kbps": self.bitrate_kbps,
            "duration_sec": self.duration_sec,
            "sha256": self.sha256,
            "has_cover": self.has_cover,
            "is_playable": self.is_playable,
            "report": self.report.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TrackManifest:
        raw_report = data.get("report") or {}
        report = CheckReport.from_dict(
            {**raw_report, "track": raw_report.get("track") or data["track_id"]}
        )
        return cls(
            track_id=str(data["track_id"]),
            title=str(data.get("title") or data["track_id"]),
            container_path=str(data["container_path"]),
            audio_source_path=data.get("audio_source_path"),
            ttml_source_path=data.get("ttml_source_path"),
            normalized_ttml_path=data.get("normalized_ttml_path"),
            lang=str(data.get("lang", "eng")),
            bitrate_kbps=int(data.get("bitrate_kbps", 256)),
            duration_sec=(
                float(data["duration_sec"])
                if data.get("duration_sec") is not None
                else None
            ),
            sha256=data.get("sha256"),
            has_cover=bool(data.get("has_cover", False)),
            report=report,
        )

    @staticmethod
    def save_manifest(path: str | Path, items: list[TrackManifest]) -> None:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "tracks": [item.to_dict() for item in items],
        }
        target.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    @staticmethod
    def load_manifest(path: str | Path) -> list[TrackManifest]:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        tracks = raw.get("tracks", raw) if isinstance(raw, dict) else raw
        return [TrackManifest.from_dict(item) for item in tracks]

