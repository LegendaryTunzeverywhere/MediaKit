"""MediaKit downloader - save video or audio from any link yt-dlp supports.

Examples:
    python download.py "https://youtu.be/..."
    python download.py "https://..." --audio mp3 -q 320 -o "D:\\Music"
    python download.py "https://..." --video 1080
    python download.py "link1" "link2" --audio wav
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from rich import box
from rich.panel import Panel

import mk_core
import mk_ui
from mk_ui import console


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="download.py",
        description="Download video or audio from a link (YouTube, X, TikTok, Instagram, and 1000+ more).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            '  python download.py "https://youtu.be/..."\n'
            '  python download.py "https://..." --audio mp3 -q 320\n'
            '  python download.py "https://..." --video 1080 -o "D:\\Videos"\n'
        ),
    )
    parser.add_argument("urls", nargs="+", help="one or more links to download")
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "-a", "--audio", choices=mk_core.AUDIO_FORMATS,
        help="download audio only, converted to this format",
    )
    group.add_argument(
        "-v", "--video", choices=("best", "1080", "720", "480", "360"),
        help="download video up to this quality (default: best)",
    )
    parser.add_argument(
        "-q", "--quality", type=int, default=192,
        help="audio bitrate in kbps (default: 192)",
    )
    parser.add_argument(
        "-o", "--out", type=Path,
        help="output folder (default: the folder saved in MediaKit settings)",
    )
    parser.add_argument(
        "--open", action="store_true",
        help="open the output folder when finished",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    console.print("[bold cyan]MediaKit[/bold cyan] [dim]· download[/dim]\n")

    try:
        mk_core.require_ffmpeg()
    except mk_core.MediaKitError as exc:
        mk_ui.show_error(str(exc), "ffmpeg missing")
        return 1

    outdir = (args.out.expanduser() if args.out else mk_core.get_output_dir())
    mode = args.video or "best"
    audio_format = args.audio
    quality = str(args.quality)

    failures = 0
    saved_count = 0

    for index, url in enumerate(args.urls, start=1):
        if len(args.urls) > 1:
            console.print(f"[bold cyan]({index}/{len(args.urls)})[/bold cyan] [white]{url}[/white]\n")

        with console.status("[cyan]reading the link...[/cyan]", spinner="dots"):
            try:
                info = mk_core.inspect_url(url)
            except mk_core.MediaKitError as exc:
                mk_ui.show_error(str(exc), "Could not read that link")
                failures += 1
                continue

        rows = [
            ("Title", info.title),
            ("From", info.uploader),
            ("Source", info.source),
            ("Type", info.kind),
        ]
        if info.duration:
            rows.append(("Duration", mk_core.format_time(info.duration)))
        mk_ui.show_info_table(rows, "Ready to download")

        try:
            with mk_ui.DownloadProgress() as progress:
                files, _result = mk_core.download_media(
                    url,
                    outdir=outdir,
                    mode=mode,
                    audio_format=audio_format,
                    audio_quality=quality,
                    info=info,
                    on_progress=progress.hook,
                    on_status=progress.status_hook,
                )
        except mk_core.MediaKitError as exc:
            mk_ui.show_error(str(exc), "Download failed")
            failures += 1
            continue
        except KeyboardInterrupt:
            console.print("\n[yellow]Download cancelled.[/yellow]")
            return 130

        mk_ui.show_download_summary(files, outdir)
        saved_count += len(files)
        console.print()

    summary = f"[green]{saved_count} file(s) saved to {outdir}[/green]"
    if failures:
        summary += f"  ·  [red]{failures} link(s) failed[/red]"
    console.print(
        Panel(summary, border_style="green" if not failures else "yellow", box=box.ROUNDED, padding=(0, 2))
    )

    if args.open and saved_count:
        try:
            mk_core.open_folder(outdir)
        except mk_core.MediaKitError as exc:
            mk_ui.show_error(str(exc))

    return 0 if not failures else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        console.print("\n[yellow]Cancelled.[/yellow]")
        sys.exit(130)
