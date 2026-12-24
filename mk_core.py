"""MediaKit core engine: audio conversion (ffmpeg) and media downloading (yt-dlp)."""

from __future__ import annotations

import glob as _glob
import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

APP_DIR = Path(__file__).resolve().parent
CONFIG_PATH = APP_DIR / "config.json"
DEFAULT_OUTPUT_DIR = Path.home() / "Downloads" / "MediaKit"

VIDEO_EXTS = {
    ".mp4", ".mkv", ".mov", ".webm", ".avi", ".flv", ".m4v", ".ts",
    ".wmv", ".3gp", ".mpg", ".mpeg", ".ogv",
}
AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".opus", ".ogg", ".wma", ".aiff"}
MEDIA_EXTS = VIDEO_EXTS | AUDIO_EXTS

AUDIO_FORMATS = ("mp3", "wav", "m4a", "flac", "opus")
AUDIO_EXT = {
    "mp3": ".mp3", "wav": ".wav", "m4a": ".m4a", "flac": ".flac", "opus": ".opus",
}

VIDEO_FORMATS = ("mp4", "mkv", "webm", "avi", "mov")
VIDEO_EXT = {
    "mp4": ".mp4", "mkv": ".mkv", "webm": ".webm", "avi": ".avi", "mov": ".mov",
}

ProgressCallback = Callable[[float | None, float], None]


class MediaKitError(Exception):
    """A problem worth showing to the user without a traceback."""


# --------------------------------------------------------------------------- #
# Formatting helpers
# --------------------------------------------------------------------------- #

def format_bytes(num: float | None) -> str:
    if num is None:
        return "?"
    try:
        num = float(num)
    except (TypeError, ValueError):
        return "?"
    if num <= 0:
        return "0 B"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if num < 1024 or unit == "TB":
            return f"{num:.0f} {unit}" if unit == "B" else f"{num:.1f} {unit}"
        num /= 1024
    return "?"


def format_time(seconds: float | None) -> str:
    if seconds is None:
        return "?"
    try:
        seconds = int(seconds)
    except (TypeError, ValueError):
        return "?"
    hours, rest = divmod(max(seconds, 0), 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h {minutes:02d}m {secs:02d}s"
    if minutes:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"


# --------------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------------- #

def load_config() -> dict[str, Any]:
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_config(config: dict[str, Any]) -> None:
    try:
        APP_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_PATH.write_text(json.dumps(config, indent=2), encoding="utf-8")
    except OSError:
        pass


def get_output_dir(config: dict[str, Any] | None = None) -> Path:
    config = load_config() if config is None else config
    raw = config.get("output_dir")
    if raw:
        return Path(str(raw)).expanduser()
    return DEFAULT_OUTPUT_DIR


# --------------------------------------------------------------------------- #
# Tool discovery
# --------------------------------------------------------------------------- #

def find_tool(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    candidates = [
        Path(r"C:\ffmpeg\bin") / f"{name}.exe",
        Path(r"C:\Program Files\ffmpeg\bin") / f"{name}.exe",
        Path.home() / "ffmpeg" / "bin" / f"{name}.exe",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def require_ffmpeg() -> tuple[str, str | None]:
    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg:
        raise MediaKitError(
            "ffmpeg was not found. Install it (for example: winget install Gyan.FFmpeg) "
            "or place ffmpeg.exe in C:\\ffmpeg\\bin."
        )
    return ffmpeg, find_tool("ffprobe")


def _import_ytdlp():
    try:
        import yt_dlp  # noqa: F401
        return yt_dlp
    except ImportError as exc:
        raise MediaKitError(
            "yt-dlp is not installed. Run:  python -m pip install -U yt-dlp"
        ) from exc


def _clean_ytdlp_error(message: str) -> str:
    message = message.replace("ERROR: ", "").strip()
    first = message.splitlines()[0] if message else "Unknown download error"
    return first[:400]


class _QuietLogger:
    """Silence yt-dlp's own console logging; MediaKit renders its own UI."""

    def debug(self, message: str) -> None:
        pass

    def info(self, message: str) -> None:
        pass

    def warning(self, message: str) -> None:
        pass

    def error(self, message: str) -> None:
        pass


# --------------------------------------------------------------------------- #
# Filesystem helpers
# --------------------------------------------------------------------------- #

def unique_path(path: Path) -> Path:
    """Never overwrite: return path, or 'name (1).ext' style when it exists."""
    if not path.exists():
        return path
    index = 1
    while True:
        candidate = path.with_name(f"{path.stem} ({index}){path.suffix}")
        if not candidate.exists():
            return candidate
        index += 1


def expand_inputs(items: list[str], recursive: bool = False) -> list[Path]:
    """Turn pasted paths, globs and folders into a clean list of files."""
    found: list[Path] = []
    for raw in items:
        text = str(raw).strip().strip('"').strip("'")
        if not text:
            continue
        path = Path(text).expanduser()
        if any(ch in text for ch in "*?[") and not path.exists():
            for hit in sorted(_glob.glob(text, recursive=recursive)):
                candidate = Path(hit)
                if candidate.is_file():
                    found.append(candidate)
            continue
        if path.is_dir():
            pattern = "**/*" if recursive else "*"
            try:
                children = sorted(path.glob(pattern))
            except OSError:
                children = []
            for child in children:
                if child.is_file() and child.suffix.lower() in MEDIA_EXTS:
                    found.append(child)
        elif path.is_file():
            found.append(path)

    seen: set[str] = set()
    unique: list[Path] = []
    for path in found:
        try:
            key = str(path.resolve()).lower()
        except OSError:
            key = str(path).lower()
        if key in seen:
            continue
        seen.add(key)
        unique.append(path)
    return unique


def probe_duration(path: Path) -> float | None:
    ffprobe = find_tool("ffprobe")
    if not ffprobe:
        return None
    try:
        result = subprocess.run(
            [
                ffprobe, "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", str(path),
            ],
            capture_output=True, text=True, timeout=30,
        )
        value = result.stdout.strip()
        return float(value) if value else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def open_folder(path: Path) -> None:
    try:
        path.mkdir(parents=True, exist_ok=True)
        import os
        os.startfile(str(path))  # type: ignore[attr-defined]
    except OSError as exc:
        raise MediaKitError(f"Could not open {path}: {exc}") from exc


# --------------------------------------------------------------------------- #
# Conversion
# --------------------------------------------------------------------------- #

def _audio_codec_args(fmt: str, bitrate: int, sample_rate: int) -> list[str]:
    if fmt == "mp3":
        return ["-c:a", "libmp3lame", "-b:a", f"{bitrate}k"]
    if fmt == "wav":
        return ["-c:a", "pcm_s16le", "-ar", str(sample_rate)]
    if fmt == "m4a":
        return ["-c:a", "aac", "-b:a", f"{bitrate}k", "-movflags", "+faststart"]
    if fmt == "flac":
        return ["-c:a", "flac"]
    if fmt == "opus":
        return ["-c:a", "libopus", "-b:a", f"{max(64, bitrate // 2)}k"]
    raise MediaKitError(f"Unsupported audio format: {fmt}")


def convert_to_audio(
    source: Path | str,
    fmt: str,
    outdir: Path | str,
    *,
    bitrate: int = 320,
    sample_rate: int = 44100,
    on_progress: ProgressCallback | None = None,
    overwrite: bool = False,
) -> Path:
    """Extract the audio track of `source` into `outdir` as `fmt`."""
    source = Path(source)
    if not source.is_file():
        raise MediaKitError(f"File not found: {source}")
    if fmt not in AUDIO_FORMATS:
        raise MediaKitError(f"Unsupported format '{fmt}'. Choose from: {', '.join(AUDIO_FORMATS)}")

    ffmpeg, _ = require_ffmpeg()
    outdir = Path(outdir).expanduser()
    outdir.mkdir(parents=True, exist_ok=True)

    target = outdir / f"{source.stem}{AUDIO_EXT[fmt]}"
    if overwrite:
        try:
            target.unlink()
        except OSError:
            pass
    else:
        target = unique_path(target)

    duration = probe_duration(source)

    args = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(source),
        "-vn", *_audio_codec_args(fmt, bitrate, sample_rate),
        "-progress", "pipe:1", "-nostats",
        str(target),
    ]

    try:
        proc = subprocess.Popen(
            args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as exc:
        raise MediaKitError(f"Could not start ffmpeg: {exc}") from exc

    def emit(fraction: float | None, seconds: float) -> None:
        if on_progress is None:
            return
        try:
            on_progress(fraction, seconds)
        except Exception:
            pass

    assert proc.stdout is not None
    for line in proc.stdout:
        line = line.strip()
        if line.startswith(("out_time_us=", "out_time_ms=")):
            try:
                seconds = int(line.split("=", 1)[1]) / 1_000_000
            except ValueError:
                continue
            fraction = None
            if duration and duration > 0:
                fraction = max(0.0, min(seconds / duration, 0.999))
            emit(fraction, seconds)
        elif line == "progress=end" and duration:
            emit(1.0, duration)

    proc.wait()
    stderr = proc.stderr.read() if proc.stderr else ""
    if proc.returncode != 0:
        try:
            target.unlink()
        except OSError:
            pass
        detail = stderr.strip().splitlines()[-1] if stderr.strip() else f"exit code {proc.returncode}"
        raise MediaKitError(f"ffmpeg could not convert {source.name}: {detail}")

    if not target.exists():
        raise MediaKitError(f"Conversion finished but no file was written for {source.name}")
    emit(1.0, duration or 0)
    return target


# --------------------------------------------------------------------------- #
# Video conversion
# --------------------------------------------------------------------------- #

def _video_codec_args(fmt: str, mode: str, crf: int, preset: str) -> list[str]:
    if mode == "copy":
        return ["-c", "copy"]
    if fmt in ("mp4", "mov", "mkv", "avi"):
        return [
            "-c:v", "libx264", "-c:a", "copy",
            "-crf", str(crf), "-preset", preset,
        ]
    if fmt == "webm":
        return [
            "-c:v", "libvpx-vp9", "-c:a", "libopus",
            "-crf", str(crf), "-b:v", "0", "-row-mt", "1",
        ]
    raise MediaKitError(f"Unsupported video format: {fmt}")


def convert_to_video(
    source: Path | str,
    fmt: str,
    outdir: Path | str,
    *,
    mode: str = "copy",
    crf: int = 23,
    preset: str = "medium",
    on_progress: ProgressCallback | None = None,
    overwrite: bool = False,
) -> Path:
    """Convert `source` video to `fmt` video format (mp4, mkv, webm, avi, mov).

    With mode="copy" the streams are remuxed without re-encoding (fastest,
    lossless). With mode="encode" the video is re-encoded (libx264 / libvpx-vp9)
    and audio is copied.
    """
    source = Path(source)
    if not source.is_file():
        raise MediaKitError(f"File not found: {source}")
    if fmt not in VIDEO_FORMATS:
        raise MediaKitError(f"Unsupported format '{fmt}'. Choose from: {', '.join(VIDEO_FORMATS)}")

    ffmpeg, _ = require_ffmpeg()
    outdir = Path(outdir).expanduser()
    outdir.mkdir(parents=True, exist_ok=True)

    target = outdir / f"{source.stem}{VIDEO_EXT[fmt]}"
    if overwrite:
        try:
            target.unlink()
        except OSError:
            pass
    else:
        target = unique_path(target)

    duration = probe_duration(source)

    args = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(source),
        *_video_codec_args(fmt, mode, crf, preset),
        "-progress", "pipe:1", "-nostats",
        str(target),
    ]

    try:
        proc = subprocess.Popen(
            args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as exc:
        raise MediaKitError(f"Could not start ffmpeg: {exc}") from exc

    def emit(fraction: float | None, seconds: float) -> None:
        if on_progress is None:
            return
        try:
            on_progress(fraction, seconds)
        except Exception:
            pass

    assert proc.stdout is not None
    for line in proc.stdout:
        line = line.strip()
        if line.startswith(("out_time_us=", "out_time_ms=")):
            try:
                seconds = int(line.split("=", 1)[1]) / 1_000_000
            except ValueError:
                continue
            fraction = None
            if duration and duration > 0:
                fraction = max(0.0, min(seconds / duration, 0.999))
            emit(fraction, seconds)
        elif line == "progress=end" and duration:
            emit(1.0, duration)

    proc.wait()
    stderr = proc.stderr.read() if proc.stderr else ""
    if proc.returncode != 0:
        try:
            target.unlink()
        except OSError:
            pass
        detail = stderr.strip().splitlines()[-1] if stderr.strip() else f"exit code {proc.returncode}"
        raise MediaKitError(f"ffmpeg could not convert {source.name}: {detail}")

    if not target.exists():
        raise MediaKitError(f"Conversion finished but no file was written for {source.name}")
    emit(1.0, duration or 0)
    return target


# --------------------------------------------------------------------------- #
# Downloading
# --------------------------------------------------------------------------- #

@dataclass
class MediaInfo:
    title: str
    uploader: str
    source: str
    url: str
    duration: float | None = None
    is_playlist: bool = False
    entry_count: int = 0
    is_live: bool = False

    @property
    def kind(self) -> str:
        if self.is_live:
            return "Live stream"
        if self.is_playlist:
            return f"Playlist · {self.entry_count} item{'s' if self.entry_count != 1 else ''}"
        return "Single item"


def inspect_url(url: str) -> MediaInfo:
    yt_dlp = _import_ytdlp()
    options = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": False,
        "extract_flat": "in_playlist",
        "socket_timeout": 30,
        "cachedir": False,
        "logger": _QuietLogger(),
    }
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=False)
    except yt_dlp.utils.DownloadError as exc:
        raise MediaKitError(_clean_ytdlp_error(str(exc))) from exc
    except Exception as exc:  # noqa: BLE001 - surface a friendly message
        raise MediaKitError(_clean_ytdlp_error(str(exc))) from exc

    if not info:
        raise MediaKitError("That link did not return any media.")

    entries = info.get("entries") or []
    is_playlist = info.get("_type") == "playlist"
    duration = info.get("duration")
    return MediaInfo(
        title=info.get("title") or "Untitled",
        uploader=info.get("uploader") or info.get("channel") or info.get("creator") or "Unknown",
        source=info.get("extractor_key") or info.get("extractor") or "Unknown",
        url=info.get("webpage_url") or url,
        duration=float(duration) if isinstance(duration, (int, float)) else None,
        is_playlist=is_playlist,
        entry_count=len(entries) if is_playlist else (1 if info.get("id") else 0),
        is_live=bool(info.get("is_live")),
    )


def _build_download_options(
    info: MediaInfo,
    outdir: Path,
    mode: str,
    audio_format: str | None,
    audio_quality: str,
    on_progress,
    on_status,
) -> dict[str, Any]:
    template = "%(title).150B [%(id)s].%(ext)s"
    if info.is_playlist:
        template = "%(playlist_title,playlist)s/" + template

    options: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "paths": {"home": str(outdir)},
        "outtmpl": template,
        "windowsfilenames": True,
        "continuedl": True,
        "overwrites": False,
        "noplaylist": not info.is_playlist,
        "retries": 10,
        "fragment_retries": 10,
        "concurrent_fragment_downloads": 4,
        "socket_timeout": 30,
        "cachedir": False,
        "logger": _QuietLogger(),
    }

    if on_progress is not None:
        options["progress_hooks"] = [on_progress]
    if on_status is not None:
        options["postprocessor_hooks"] = [on_status]

    if audio_format:
        options["format"] = "bestaudio/best"
        options["postprocessors"] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": audio_format,
                "preferredquality": str(audio_quality),
            },
            {"key": "FFmpegMetadata", "add_metadata": True},
        ]
    else:
        height = {"best": None, "1080": 1080, "720": 720, "480": 480, "360": 360}.get(mode)
        if height:
            options["format"] = (
                f"bv*[height<={height}]+ba/b[height<={height}]/b"
            )
        else:
            options["format"] = "bv*+ba/b"
        options["merge_output_format"] = "mp4/mkv"

    return options


def _is_youtube(url: str) -> bool:
    try:
        host = urlparse(url).netloc.lower()
    except ValueError:
        return False
    return (
        host.endswith("youtube.com")
        or host.endswith("youtu.be")
        or host.endswith("youtube-nocookie.com")
    )


def _snapshot_media(outdir: Path) -> dict[str, tuple[int, int]]:
    """Map media files in a folder to (mtime_ns, size) so we can spot new ones."""
    snapshot: dict[str, tuple[int, int]] = {}
    try:
        candidates = outdir.rglob("*")
        for path in candidates:
            if not path.is_file() or path.name.endswith(".part"):
                continue
            if path.suffix.lower() not in MEDIA_EXTS:
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            snapshot[str(path)] = (stat.st_mtime_ns, stat.st_size)
    except OSError:
        return {}
    return snapshot


def _collect_outputs(result: Any, outdir: Path) -> list[Path]:
    found: dict[str, Path] = {}
    ids: set[str] = set()

    def walk(node: Any) -> None:
        if not isinstance(node, dict):
            return
        for key in ("filepath", "_filename"):
            value = node.get(key)
            if value:
                candidate = Path(value)
                if candidate.is_file() and candidate.suffix.lower() in MEDIA_EXTS:
                    found[str(candidate)] = candidate
        for download in node.get("requested_downloads") or []:
            value = download.get("filepath")
            if value:
                candidate = Path(value)
                if candidate.is_file() and candidate.suffix.lower() in MEDIA_EXTS:
                    found[str(candidate)] = candidate
        if node.get("id"):
            ids.add(str(node["id"]))
        for entry in node.get("entries") or []:
            walk(entry)

    walk(result)
    for media_id in ids:
        marker = f"[{media_id}]"
        try:
            candidates = list(outdir.rglob("*"))
        except OSError:
            candidates = []
        for path in candidates:
            if (
                path.is_file()
                and marker in path.name
                and path.suffix.lower() in MEDIA_EXTS
                and not path.name.endswith(".part")
            ):
                found[str(path)] = path

    return sorted(found.values(), key=lambda p: str(p).lower())


def download_media(
    url: str,
    *,
    outdir: Path | str,
    mode: str = "best",
    audio_format: str | None = None,
    audio_quality: str = "192",
    info: MediaInfo | None = None,
    on_progress=None,
    on_status=None,
) -> tuple[list[Path], Any]:
    """Download a link. Returns (saved files, raw yt-dlp result)."""
    yt_dlp = _import_ytdlp()
    outdir = Path(outdir).expanduser()
    outdir.mkdir(parents=True, exist_ok=True)
    if info is None:
        info = inspect_url(url)

    options = _build_download_options(
        info, outdir, mode, audio_format, audio_quality, on_progress, on_status
    )
    if _is_youtube(url):
        # The default web client is often blocked with HTTP 403; android+web
        # works far more reliably while still exposing the full format list.
        options["extractor_args"] = {"youtube": {"player_client": ["android", "web"]}}

    before = _snapshot_media(outdir)

    for attempt in range(2):
        try:
            with yt_dlp.YoutubeDL(options) as ydl:
                result = ydl.extract_info(url, download=True)
            break
        except yt_dlp.utils.DownloadError as exc:
            if attempt == 0 and "extractor_args" in options:
                options.pop("extractor_args", None)
                continue
            raise MediaKitError(_clean_ytdlp_error(str(exc))) from exc
        except Exception as exc:  # noqa: BLE001
            raise MediaKitError(_clean_ytdlp_error(str(exc))) from exc

    after = _snapshot_media(outdir)
    files = sorted(
        (Path(path) for path, signature in after.items() if before.get(path) != signature),
        key=lambda item: str(item).lower(),
    )
    if not files:
        files = _collect_outputs(result, outdir)
    if not files:
        raise MediaKitError("The download finished but no media file was found.")
    return files, result
