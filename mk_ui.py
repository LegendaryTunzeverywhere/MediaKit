"""Shared terminal UI for MediaKit: banner, progress bars and summaries."""

from __future__ import annotations

import sys
from pathlib import Path

from rich import box
from rich.align import Align
from rich.console import Console, Group
from rich.panel import Panel
from rich.progress import BarColumn, Progress, SpinnerColumn, TextColumn
from rich.table import Table
from rich.text import Text

import mk_core

if not sys.stdout.isatty():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError, ValueError):
        pass

console = Console(highlight=False)

ACCENT = "cyan"


def show_banner() -> None:
    title = Text("MEDIAKIT", style="bold white")
    tagline = Text("download anything  ·  convert anything", style="dim")
    subtitle = Text("mp4 → mp3 / wav   |   links → video / audio", style="cyan")
    console.print()
    console.print(
        Panel(
            Align.center(Group(title, tagline, Text(""), subtitle)),
            box=box.ROUNDED,
            border_style="cyan",
            padding=(1, 6),
        )
    )
    console.print("[dim]  Powered by yt-dlp + ffmpeg[/dim]\n")


def _short(text: str, limit: int = 46) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."


def show_error(message: str, title: str = "Something went wrong") -> None:
    console.print(
        Panel(
            Text(message, style="white"),
            title=f"[bold red]{title}",
            border_style="red",
            box=box.ROUNDED,
            padding=(0, 2),
        )
    )


def show_info_table(rows: list[tuple[str, str]], title: str) -> None:
    table = Table.grid(padding=(0, 2))
    table.add_column(style="dim", justify="right", no_wrap=True)
    table.add_column(style="white")
    for label, value in rows:
        table.add_row(label, value)
    console.print(
        Panel(table, title=f"[bold {ACCENT}]{title}", border_style=ACCENT, box=box.ROUNDED)
    )


def show_inputs(items: list[Path]) -> None:
    table = Table(
        box=box.SIMPLE_HEAD, header_style="bold cyan", expand=True,
        show_edge=False, pad_edge=False,
    )
    table.add_column("File", style="white", overflow="fold")
    table.add_column("Size", style="dim", justify="right", no_wrap=True)
    for path in items[:14]:
        try:
            size = mk_core.format_bytes(path.stat().st_size)
        except OSError:
            size = "?"
        table.add_row(str(path), size)
    if len(items) > 14:
        table.add_row(f"... and {len(items) - 14} more", "")
    console.print(
        Panel(
            table,
            title=f"[bold {ACCENT}]{len(items)} file(s) found",
            border_style=ACCENT,
            box=box.ROUNDED,
        )
    )


class DownloadProgress:
    """Rich progress display driven by yt-dlp progress hooks."""

    PP_LABELS = {
        "FFmpegExtractAudio": "extracting audio",
        "FFmpegMerger": "merging video + audio",
        "FFmpegMetadata": "writing metadata",
        "FFmpegVideoConvertor": "converting video",
        "MoveFiles": "finishing up",
        "ModifyChapters": "trimming",
        "SplitChapters": "splitting",
    }

    def __init__(self) -> None:
        self.progress = Progress(
            SpinnerColumn(style=ACCENT),
            TextColumn("[bold {0}]{{task.description}}".format(ACCENT)),
            BarColumn(bar_width=None, complete_style=ACCENT, finished_style="green"),
            TextColumn("[dim]{task.fields[stats]}"),
            console=console,
            expand=True,
        )
        self.task = None
        self._total = 0

    def __enter__(self) -> "DownloadProgress":
        self.progress.start()
        self.task = self.progress.add_task("preparing download...", total=None, stats="")
        return self

    def __exit__(self, *exc_info) -> None:
        self.progress.stop()

    def _update(self, **fields) -> None:
        if self.task is not None:
            self.progress.update(self.task, **fields)

    def hook(self, data: dict) -> None:
        status = data.get("status")
        if status == "downloading":
            total = data.get("total_bytes") or data.get("total_bytes_estimate") or 0
            done = data.get("downloaded_bytes") or 0
            self._total = total or done
            speed = data.get("speed")
            eta = data.get("eta")
            name = Path(data.get("filename") or "").name

            parts = [
                f"{mk_core.format_bytes(done)} / {mk_core.format_bytes(total)}" if total
                else f"{mk_core.format_bytes(done)}"
            ]
            if speed:
                parts.append(f"{mk_core.format_bytes(speed)}/s")
            if eta is not None:
                parts.append(f"ETA {mk_core.format_time(eta)}")

            self._update(
                total=total or None,
                completed=done,
                description=f"downloading {_short(name, 40)}" if name else "downloading",
                stats="  ·  ".join(parts),
            )
        elif status == "finished":
            self._update(
                completed=self._total or None,
                description="download complete · processing",
                stats="merging / converting...",
            )

    def status_hook(self, data: dict) -> None:
        state = data.get("status")
        postprocessor = str(data.get("postprocessor") or "processing")
        label = self.PP_LABELS.get(postprocessor, "processing")
        if state in ("started", "processing"):
            self._update(description=f"processing · {label}", stats="")
        elif state == "finished":
            self._update(description=f"finished · {label}", stats="")


def convert_batch(
    items: list[Path],
    fmt: str,
    outdir: Path,
    *,
    bitrate: int = 320,
    sample_rate: int = 44100,
    mode: str = "copy",
    crf: int = 23,
    preset: str = "medium",
    overwrite: bool = False,
) -> tuple[list[tuple[Path, Path]], list[tuple[Path, str]]]:
    """Convert files one by one with a progress bar. Returns (results, errors)."""
    results: list[tuple[Path, Path]] = []
    errors: list[tuple[Path, str]] = []
    total = len(items)

    for index, source in enumerate(items, start=1):
        console.print(
            f"[dim]({index}/{total})[/dim] [bold white]{source.name}[/bold white]"
        )
        duration = mk_core.probe_duration(source)
        with Progress(
            SpinnerColumn(style=ACCENT),
            TextColumn("[bold {0}]{{task.description}}".format(ACCENT)),
            BarColumn(bar_width=None, complete_style=ACCENT, finished_style="green"),
            TextColumn("[dim]{task.fields[stats]}"),
            console=console,
            expand=True,
        ) as progress:
            task = progress.add_task(
                f"converting to {fmt.upper()}", total=100, completed=0, stats="starting..."
            )

            def on_progress(fraction: float | None, seconds: float) -> None:
                if fraction is None:
                    progress.update(
                        task, stats=f"{mk_core.format_time(seconds)} processed"
                    )
                else:
                    progress.update(
                        task,
                        completed=int(fraction * 100),
                        stats=(
                            f"{int(fraction * 100)}%  ·  "
                            f"{mk_core.format_time(seconds)} / {mk_core.format_time(duration)}"
                        ),
                    )

            try:
                if fmt in mk_core.VIDEO_FORMATS:
                    output = mk_core.convert_to_video(
                        source, fmt, outdir,
                        mode=mode, crf=crf, preset=preset,
                        on_progress=on_progress, overwrite=overwrite,
                    )
                else:
                    output = mk_core.convert_to_audio(
                        source, fmt, outdir,
                        bitrate=bitrate,
                        sample_rate=sample_rate,
                        on_progress=on_progress, overwrite=overwrite,
                    )
            except mk_core.MediaKitError as exc:
                progress.update(task, description="[red]failed", stats="")
                errors.append((source, str(exc)))
            else:
                size = mk_core.format_bytes(output.stat().st_size)
                progress.update(
                    task, completed=100, description="[green]done",
                    stats=f"saved  ·  {size}",
                )
                results.append((source, output))

    return results, errors


def show_results(
    results: list[tuple[Path, Path]],
    errors: list[tuple[Path, str]],
    *,
    fmt: str | None = None,
) -> None:
    if results:
        table = Table(
            box=box.SIMPLE_HEAD, header_style=f"bold {ACCENT}", expand=True,
            show_edge=False, pad_edge=False,
        )
        table.add_column("Converted file", style="white", overflow="fold")
        table.add_column("Size", style="dim", justify="right", no_wrap=True)
        for _source, output in results:
            table.add_row(str(output), mk_core.format_bytes(output.stat().st_size))
        console.print(
            Panel(
                table,
                title=f"[bold green]{len(results)} file(s) ready",
                border_style="green",
                box=box.ROUNDED,
            )
        )
    if errors:
        table = Table(
            box=box.SIMPLE_HEAD, header_style="bold red", expand=True,
            show_edge=False, pad_edge=False,
        )
        table.add_column("File", style="white", overflow="fold")
        table.add_column("Problem", style="red", overflow="fold")
        for source, message in errors:
            table.add_row(str(source), message)
        console.print(
            Panel(
                table,
                title=f"[bold red]{len(errors)} file(s) could not be converted",
                border_style="red",
                box=box.ROUNDED,
            )
        )


def show_download_summary(files: list[Path], outdir: Path) -> None:
    table = Table(
        box=box.SIMPLE_HEAD, header_style=f"bold {ACCENT}", expand=True,
        show_edge=False, pad_edge=False,
    )
    table.add_column("Saved file", style="white", overflow="fold")
    table.add_column("Size", style="dim", justify="right", no_wrap=True)
    for path in files[:12]:
        table.add_row(str(path), mk_core.format_bytes(path.stat().st_size))
    if len(files) > 12:
        table.add_row(f"... and {len(files) - 12} more", "")

    console.print(
        Panel(
            table,
            title=f"[bold green]Download complete  ·  {len(files)} file(s)",
            subtitle=f"[dim]{outdir}[/dim]",
            border_style="green",
            box=box.ROUNDED,
        )
    )
