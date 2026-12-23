# MediaKit

A friendly menu and command-line toolkit for downloading media links and converting video/audio files. Built with Python, [yt-dlp](https://github.com/yt-dlp/yt-dlp), [Rich](https://github.com/Textualize/rich), and [InquirerPy](https://github.com/kylepollack/inquirerpy).

## Files

| File | Purpose |
|------|---------|
| `mediakit.py` | Interactive menu: pick links, format, quality, and destination |
| `download.py` | CLI downloader |
| `convert.py` | CLI audio converter (video → MP3/WAV/M4A/FLAC/Opus) |
| `mk_core.py` | Shared core: config, progress, formatting helpers |
| `mk_ui.py` | Shared Rich UI helpers |
| `MediaKit.bat` | Windows launcher for the interactive menu |
| `Convert-Drop.bat` | Windows launcher: convert dropped files to MP3/WAV |

## Requirements

- Python 3
- `pip install -r requirements.txt` (rich, InquirerPy, yt-dlp)
- ffmpeg (needed for audio conversion): `winget install Gyan.FFmpeg` or add `ffmpeg` to PATH manually

## Usage

Interactive menu:

```
python mediakit.py
```

CLI downloader:

```
python download.py <URL> [URL ...] [-a mp3|wav|m4a|flac|opus] [-v best|1080|720|480|360] [-q 192] [-o <DIR>]
```

CLI converter:

```
python convert.py <file> [file ...] [--to mp3|wav|m4a|flac|opus] [--recursive] [-o <DIR>]
```

Windows: double-click `MediaKit.bat` or `Convert-Drop.bat` (each checks that Python is on PATH).

## First run / configuration

On first start, `mediakit.py` writes `config.json` next to the script with your default output folder. To customize it before the first run, copy `config.example.json` to `config.json` and edit the path. The default output directory is `%USERPROFILE%\Downloads\MediaKit`.

## License

MIT — see `LICENSE`.
