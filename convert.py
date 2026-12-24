"""MediaKit converter - extract audio (MP3/WAV/M4A/FLAC/Opus) or convert
video from one format to another (MP4/MKV/WebM/AVI/MOV) with ffmpeg.

Examples:
    python convert.py video.mp4
    python convert.py clip1.mp4 clip2.mkv --to wav -o "D:\\Music"
    python convert.py "C:\\Videos" --to mp3 --recursive
    python convert.py movie.mkv --to mp4 --mode copy                (remux, lossless)
    python convert.py movie.webm --to mp4 --mode encode --crf 20     (re-encode)
    python convert.py                       (interactive prompts)
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from InquirerPy import inquirer
from rich import box
from rich.panel import Panel

import mk_core
import mk_ui
from mk_ui import console

PRESET_LABELS = [
    ("MP3 · 320 kbps  -  best quality", "mp3", 320),
    ("MP3 · 192 kbps  -  balanced", "mp3", 192),
    ("MP3 · 128 kbps  -  smallest", "mp3", 128),
    ("WAV · 16-bit, 44.1 kHz  -  uncompressed", "wav", 0),
    ("M4A · AAC 192 kbps", "m4a", 192),
    ("FLAC · lossless", "flac", 0),
    ("Opus · 96 kbps  -  speech / tiny files", "opus", 96),
    ("MP4 · remux (copy, fastest)", "mp4", 0),
    ("MKV · remux (copy, fastest)", "mkv", 0),
    ("WebM · remux (copy, fastest)", "webm", 0),
    ("MP4 · H.264 encode", "mp4", 23),
    ("MKV · H.264 encode", "mkv", 23),
    ("WebM · VP9 encode", "webm", 23),
]


def parse_loose_paths(text: str) -> list[str]:
    quoted = re.findall(r'"([^"]+)"', text) + re.findall(r"'([^']+)'", text)
    if quoted:
        remainder = re.sub(r'"[^"]*"|\'[^\']*\'', " ", text)
        leftover = [part.strip() for part in re.split(r"[;,\n]+", remainder) if part.strip()]
        return quoted + leftover
    plain = text.strip().strip('"').strip("'")
    if plain and Path(plain).expanduser().exists():
        return [plain]
    parts = re.split(r"[;\n]+", text)
    if len(parts) == 1:
        parts = re.split(r"\s*,\s*", text)
    return [part.strip() for part in parts if part.strip()]


def ask_preset() -> tuple[str, int]:
    choice = inquirer.select(
        message="Convert to:",
        choices=[{"name": label, "value": (fmt, bitrate)} for label, fmt, bitrate in PRESET_LABELS],
        default=("mp3", 320),
        qmark=">",
        pointer=">",
        amark=">",
        height=10,
    ).execute()
    return choice


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="convert.py",
        description="Extract audio from video (or re-encode audio) with ffmpeg.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python convert.py video.mp4\n"
            '  python convert.py a.mp4 b.mkv --to wav -o "D:\\Music"\n'
            '  python convert.py "C:\\Videos" --to mp3 --recursive\n'
        ),
    )
    parser.add_argument(
        "inputs", nargs="*",
        help="media files, folders, or glob patterns (drag and drop works)",
    )
    parser.add_argument(
        "-t", "--to", choices=(*mk_core.AUDIO_FORMATS, *mk_core.VIDEO_FORMATS),
        help="output format (asked interactively when omitted)",
    )
    parser.add_argument(
        "-b", "--bitrate", type=int, default=320,
        help="bitrate in kbps for MP3/M4A (default: 320; Opus uses half)",
    )
    parser.add_argument(
        "--mode", choices=("copy", "encode"), default="copy",
        help="video conversion mode: copy remuxes without re-encoding "
             "(fastest, lossless); encode re-encodes video (default: copy)",
    )
    parser.add_argument(
        "--crf", type=int, default=23,
        help="quality for video encode (lower = better, default: 23)",
    )
    parser.add_argument(
        "--preset", type=str, default="medium",
        help="encoder speed preset for video encode (default: medium)",
    )
    parser.add_argument(
        "-o", "--out", type=Path,
        help="output folder (default: the folder saved in MediaKit settings)",
    )
    parser.add_argument(
        "-r", "--recursive", action="store_true",
        help="include subfolders when a folder is given",
    )
    parser.add_argument(
        "--overwrite", action="store_true",
        help="overwrite existing files instead of creating 'name (1).ext'",
    )
    parser.add_argument(
        "--open", action="store_true",
        help="open the output folder when finished",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    console.print("[bold cyan]MediaKit[/bold cyan] [dim]· convert[/dim]\n")

    raw_inputs = list(args.inputs)
    if not raw_inputs:
        typed = inquirer.text(
            message="Drop a file here or paste one or more paths:",
            qmark=">",
            amark=">",
        ).execute()
        raw_inputs = parse_loose_paths(typed)

    items = mk_core.expand_inputs(raw_inputs, recursive=args.recursive)
    if not items:
        mk_ui.show_error(
            "No media files were found. Check the path, or drag a file into the window.",
            "Nothing to convert",
        )
        return 1

    try:
        mk_core.require_ffmpeg()
    except mk_core.MediaKitError as exc:
        mk_ui.show_error(str(exc), "ffmpeg missing")
        return 1

    if args.to:
        fmt = args.to
        bitrate = args.bitrate
    elif sys.stdin.isatty():
        fmt, bitrate = ask_preset()
    else:
        fmt, bitrate = "mp3", args.bitrate

    outdir = (args.out.expanduser() if args.out else mk_core.get_output_dir())
    mk_ui.show_inputs(items)
    console.print(
        f"[dim]Format:[/dim] [white]{fmt.upper()}  ·  "
        f"[dim]Output:[/dim] [white]{outdir}[/white]\n"
    )

    if fmt in mk_core.VIDEO_FORMATS:
        if args.to:
            mode, crf, preset = args.mode, args.crf, args.preset
        else:
            # interactive presets store crf in bitrate; bitrate==0 => copy/remux
            mode = "copy" if bitrate == 0 else "encode"
            crf = bitrate if bitrate > 0 else 23
            preset = "medium"
        results, errors = mk_ui.convert_batch(
            items, fmt, outdir,
            mode=mode, crf=crf, preset=preset,
            overwrite=args.overwrite,
        )
    else:
        results, errors = mk_ui.convert_batch(
            items, fmt, outdir,
            bitrate=bitrate, overwrite=args.overwrite,
        )
    console.print()
    mk_ui.show_results(results, errors)

    if args.open and results:
        try:
            mk_core.open_folder(outdir)
        except mk_core.MediaKitError as exc:
            mk_ui.show_error(str(exc))

    if results and not errors:
        console.print(
            Panel(
                f"[green]{len(results)} file(s) converted successfully.[/green]",
                border_style="green",
                box=box.ROUNDED,
                padding=(0, 2),
            )
        )
    return 0 if results and not errors else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        console.print("\n[yellow]Cancelled.[/yellow]")
        sys.exit(130)
