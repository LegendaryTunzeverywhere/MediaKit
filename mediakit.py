"""MediaKit - a friendly menu for downloading links and converting video to audio."""

from __future__ import annotations

import re
import sys
from pathlib import Path

from InquirerPy import inquirer
from InquirerPy.separator import Separator
from rich import box
from rich.panel import Panel

from rich.text import Text

import mk_core
import mk_ui
from mk_ui import console

AUDIO_PRESETS = [
    ("MP3 · 320 kbps  -  best quality", "mp3", 320),
    ("MP3 · 192 kbps  -  balanced", "mp3", 192),
    ("MP3 · 128 kbps  -  smallest", "mp3", 128),
    ("WAV · 16-bit, 44.1 kHz  -  uncompressed", "wav", 0),
    ("M4A · AAC 192 kbps", "m4a", 192),
    ("FLAC · lossless", "flac", 0),
    ("Opus · 96 kbps  -  speech / tiny files", "opus", 96),
]

VIDEO_PRESETS = [
    ("MP4 · remux (copy, fastest)", "mp4", 0),
    ("MKV · remux (copy, fastest)", "mkv", 0),
    ("WebM · remux (copy, fastest)", "webm", 0),
    ("MP4 · H.264 encode", "mp4", 23),
    ("MKV · H.264 encode", "mkv", 23),
    ("WebM · VP9 encode", "webm", 23),
]

DOWNLOAD_CHOICES = [
    {"name": "Video Â· best available quality", "value": ("video", "best", None, 0)},
    {"name": "Video Â· up to 1080p", "value": ("video", "1080", None, 0)},
    {"name": "Video Â· up to 720p", "value": ("video", "720", None, 0)},
    {"name": "Video Â· up to 480p (smaller file)", "value": ("video", "480", None, 0)},
    Separator("  Audio only"),
    {"name": "Audio Â· MP3 320 kbps", "value": ("audio", "best", "mp3", 320)},
    {"name": "Audio Â· MP3 192 kbps", "value": ("audio", "best", "mp3", 192)},
    {"name": "Audio Â· WAV (uncompressed)", "value": ("audio", "best", "wav", 0)},
    {"name": "Audio Â· M4A (AAC 192 kbps)", "value": ("audio", "best", "m4a", 192)},
    {"name": "Audio Â· FLAC (lossless)", "value": ("audio", "best", "flac", 0)},
]

CONVERT_CHOICES = [
    {"name": label, "value": (fmt, bitrate)} for label, fmt, bitrate in AUDIO_PRESETS
]

VIDEO_CONVERT_CHOICES = [
    {"name": label, "value": (fmt, bitrate)} for label, fmt, bitrate in VIDEO_PRESETS
]

YES = {"name": "Yes", "value": True}
NO = {"name": "No", "value": False}


def parse_paths(text: str) -> list[str]:
    text = (text or "").strip()
    if not text:
        return []
    plain = text.strip('"').strip("'")
    if Path(plain).expanduser().exists():
        return [plain]

    quoted = re.findall(r'"([^"]+)"', text) + re.findall(r"'([^']+)'", text)
    if quoted:
        remainder = re.sub(r'"[^"]*"|\'[^\']*\'', " ", text)
        leftover = [part.strip() for part in re.split(r"[;,\n]+", remainder) if part.strip()]
        return quoted + leftover

    parts = re.split(r"[;\n]+", text)
    if len(parts) == 1:
        parts = re.split(r"\s*,\s*", text)
    return [part.strip() for part in parts if part.strip()]


def ask_folder(default: Path, message: str = "Save to folder:") -> Path:
    while True:
        raw = inquirer.text(
            message=message,
            default=str(default),
            qmark=">",
            amark=">",
        ).execute()
        cleaned = (raw or "").strip().strip('"')
        if not cleaned:
            console.print("[red]Please enter a folder path.[/red]")
            continue
        return Path(cleaned).expanduser()


def ask_url() -> str:
    while True:
        url = inquirer.text(
            message="Paste the video or audio link:",
            qmark=">",
            amark=">",
            validate=lambda value: (
                value.strip().startswith(("http://", "https://"))
                or "Enter a full link starting with http:// or https://"
            ),
        ).execute()
        return url.strip()


def ask_audio_preset(message: str = "Convert to:", choices: list | None = None) -> tuple[str, int]:
    choice = inquirer.select(
        message=message,
        choices=choices or CONVERT_CHOICES,
        default=(choices or CONVERT_CHOICES)[0]["value"],
        qmark=">",
        pointer=">",
        amark=">",
        height=10,
    ).execute()
    return choice


def remember_folder(config: dict, folder: Path) -> None:
    config["output_dir"] = str(folder)
    mk_core.save_config(config)


# --------------------------------------------------------------------------- #
# Flows
# --------------------------------------------------------------------------- #

def flow_download(config: dict) -> None:
    url = ask_url()

    with console.status("[cyan]reading the link...[/cyan]", spinner="dots"):
        try:
            info = mk_core.inspect_url(url)
        except mk_core.MediaKitError as exc:
            mk_ui.show_error(str(exc), "Could not read that link")
            return

    rows = [
        ("Title", info.title),
        ("From", info.uploader),
        ("Source", info.source),
        ("Type", info.kind),
    ]
    if info.duration:
        rows.append(("Duration", mk_core.format_time(info.duration)))
    mk_ui.show_info_table(rows, "Ready to download")

    choice = inquirer.select(
        message="Download as:",
        choices=DOWNLOAD_CHOICES,
        default=DOWNLOAD_CHOICES[0]["value"],
        qmark=">",
        pointer=">",
        amark=">",
        height=12,
    ).execute()
    kind, mode, audio_format, bitrate = choice

    folder = ask_folder(mk_core.get_output_dir(config))
    remember_folder(config, folder)

    console.print()
    files: list[Path] = []
    try:
        with mk_ui.DownloadProgress() as progress:
            files, _result = mk_core.download_media(
                url,
                outdir=folder,
                mode=mode,
                audio_format=audio_format,
                audio_quality=str(bitrate or 192),
                info=info,
                on_progress=progress.hook,
                on_status=progress.status_hook,
            )
    except mk_core.MediaKitError as exc:
        mk_ui.show_error(str(exc), "Download failed")
        return
    except KeyboardInterrupt:
        console.print("\n[yellow]Download cancelled.[/yellow]")
        return

    mk_ui.show_download_summary(files, folder)

    if kind == "video":
        convert_now = inquirer.select(
            message="Also extract the audio from this download?",
            choices=[YES, NO],
            default=True,
            qmark=">",
            pointer=">",
            amark=">",
        ).execute()
        if convert_now:
            fmt, audio_bitrate = ask_audio_preset("Audio format for the converted copy:")
            results, errors = mk_ui.convert_batch(
                files, fmt, folder,
                bitrate=audio_bitrate or 320,
            )
            mk_ui.show_results(results, errors)

    open_now = inquirer.select(
        message="Open the folder now?",
        choices=[YES, NO],
        default=True,
        qmark=">",
        pointer=">",
        amark=">",
    ).execute()
    if open_now:
        try:
            mk_core.open_folder(folder)
        except mk_core.MediaKitError as exc:
            mk_ui.show_error(str(exc))


def finish_convert(
    items: list[Path], fmt: str, bitrate: int, folder: Path, config: dict
) -> None:
    remember_folder(config, folder)
    folder.mkdir(parents=True, exist_ok=True)
    console.print(
        f"\n[bold cyan]Converting {len(items)} file(s) to {fmt.upper()}[/bold cyan]"
    )
    console.print(f"[dim]Saving to {folder}[/dim]\n")
    results, errors = mk_ui.convert_batch(
        items, fmt, folder, bitrate=bitrate or 320
    )
    console.print()
    mk_ui.show_results(results, errors)

    if results:
        open_now = inquirer.select(
            message="Open the output folder?",
            choices=[YES, NO],
            default=True,
            qmark=">",
            pointer=">",
            amark=">",
        ).execute()
        if open_now:
            try:
                mk_core.open_folder(folder)
            except mk_core.MediaKitError as exc:
                mk_ui.show_error(str(exc))


def flow_convert(config: dict) -> None:
    raw = inquirer.text(
        message="Drop a file here or paste one or more paths:",
        qmark=">",
        amark=">",
    ).execute()
    items = mk_core.expand_inputs(parse_paths(raw))
    if not items:
        mk_ui.show_error(
            "No media files were found. Drag a file into this window or paste its full path.",
            "Nothing to convert",
        )
        return

    try:
        mk_core.require_ffmpeg()
    except mk_core.MediaKitError as exc:
        mk_ui.show_error(str(exc), "ffmpeg missing")
        return

    mk_ui.show_inputs(items)
    fmt, bitrate = ask_audio_preset("Convert to:")
    folder = ask_folder(mk_core.get_output_dir(config))
    finish_convert(items, fmt, bitrate, folder, config)


def flow_convert_video(config: dict) -> None:
    raw = inquirer.text(
        message="Drop a video file here or paste one or more paths:",
        qmark=">",
        amark=">",
    ).execute()
    items = mk_core.expand_inputs(parse_paths(raw))
    if not items:
        mk_ui.show_error(
            "No video files were found. Drag a file into this window or paste its full path.",
            "Nothing to convert",
        )
        return

    try:
        mk_core.require_ffmpeg()
    except mk_core.MediaKitError as exc:
        mk_ui.show_error(str(exc), "ffmpeg missing")
        return

    mk_ui.show_inputs(items)
    fmt, bitrate = ask_audio_preset("Convert video to:", choices=VIDEO_CONVERT_CHOICES)
    folder = ask_folder(mk_core.get_output_dir(config))
    remember_folder(config, folder)
    folder.mkdir(parents=True, exist_ok=True)

    mode = "copy" if bitrate == 0 else "encode"
    crf = bitrate if bitrate > 0 else 23
    preset = "medium"
    console.print(
        f"\n[bold cyan]Converting {len(items)} file(s) to {fmt.upper()} ({mode})[/bold cyan]"
    )
    console.print(f"[dim]Saving to {folder}[/dim]\n")
    results, errors = mk_ui.convert_batch(
        items, fmt, folder,
        mode=mode, crf=crf, preset=preset,
    )
    console.print()
    mk_ui.show_results(results, errors)

    if results:
        open_now = inquirer.select(
            message="Open the output folder?",
            choices=[YES, NO],
            default=True,
            qmark=">",
            pointer=">",
            amark=">",
        ).execute()
        if open_now:
            try:
                mk_core.open_folder(folder)
            except mk_core.MediaKitError as exc:
                mk_ui.show_error(str(exc))


def flow_batch(config: dict) -> None:
    folder = ask_folder(Path.home() / "Downloads", "Folder to scan:")
    recursive = inquirer.select(
        message="Include subfolders?",
        choices=[YES, NO],
        default=False,
        qmark=">",
        pointer=">",
        amark=">",
    ).execute()

    items = mk_core.expand_inputs([str(folder)], recursive=recursive)
    if not items:
        mk_ui.show_error(
            f"No audio or video files were found in {folder}.",
            "Nothing to convert",
        )
        return

    try:
        mk_core.require_ffmpeg()
    except mk_core.MediaKitError as exc:
        mk_ui.show_error(str(exc), "ffmpeg missing")
        return

    mk_ui.show_inputs(items)
    fmt, bitrate = ask_audio_preset("Convert everything to:")
    outdir = ask_folder(mk_core.get_output_dir(config), "Save the results to:")
    finish_convert(items, fmt, bitrate, outdir, config)


def flow_open(config: dict) -> None:
    folder = mk_core.get_output_dir(config)
    try:
        mk_core.open_folder(folder)
        console.print(f"[green]Opened[/green] [white]{folder}[/white]")
    except mk_core.MediaKitError as exc:
        mk_ui.show_error(str(exc), "Could not open folder")


# --------------------------------------------------------------------------- #
# Main loop
# --------------------------------------------------------------------------- #

MENU = [
    {"name": "Download a video or audio link", "value": "download"},
    {"name": "Convert a file to MP3 / WAV", "value": "convert"},
    {"name": "Convert video between formats", "value": "convert_video"},
    {"name": "Batch convert a folder", "value": "batch"},
    {"name": "Open the output folder", "value": "open"},
    Separator(),
    {"name": "Quit", "value": "quit"},
]


def main() -> int:
    config = mk_core.load_config()
    mk_ui.show_banner()
    console.print(f"[dim]Default save folder:[/dim] [white]{mk_core.get_output_dir(config)}[/white]\n")

    actions = {
        "download": flow_download,
        "convert": flow_convert,
        "convert_video": flow_convert_video,
        "batch": flow_batch,
        "open": flow_open,
    }

    try:
        while True:
            choice = inquirer.select(
                message="What would you like to do?",
                choices=MENU,
                default="download",
                qmark=">",
                pointer=">",
                amark=">",
                height=10,
            ).execute()

            if choice == "quit":
                break

            console.print()
            try:
                actions[choice](config)
            except mk_core.MediaKitError as exc:
                mk_ui.show_error(str(exc))
            except KeyboardInterrupt:
                console.print("\n[yellow]Cancelled. Back to the menu.[/yellow]")
            console.print()
    except (KeyboardInterrupt, EOFError):
        pass

    console.print(
        Panel(
            Text("Thanks for using MediaKit.  Bye.", style="white"),
            border_style="cyan",
            box=box.ROUNDED,
            padding=(0, 2),
        )
    )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        console.print("\n[yellow]Interrupted.[/yellow]")
        sys.exit(130)
