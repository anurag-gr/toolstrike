#!/usr/bin/env python3
"""Record a headless GIF of the ToolStrike report. Exits non-zero if a selector is missing."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def main() -> None:
    if len(sys.argv) != 3:
        raise SystemExit("usage: record_gif.py <html> <out.gif>")
    html = Path(sys.argv[1]).resolve()
    out = Path(sys.argv[2]).resolve()
    if not html.is_file():
        raise SystemExit(f"missing html: {html}")
    out.parent.mkdir(parents=True, exist_ok=True)
    from playwright.sync_api import sync_playwright

    with tempfile.TemporaryDirectory() as tmp:
        video_dir = Path(tmp) / "video"
        frames = Path(tmp) / "frames"
        video_dir.mkdir()
        frames.mkdir()
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="chrome", headless=True)
            context = browser.new_context(
                viewport={"width": 1280, "height": 720},
                record_video_dir=str(video_dir),
                record_video_size={"width": 1280, "height": 720},
            )
            page = context.new_page()
            page.goto(html.as_uri() + "?autoplay=1")
            page.wait_for_selector("[data-testid=graph][data-ready='1']", timeout=15000)
            page.wait_for_timeout(3000)
            _click(page, "[data-testid=red-only]")
            page.wait_for_timeout(2000)
            _click(page, "[data-testid=play-attack]")
            page.wait_for_timeout(5000)
            _click(page, "[data-path-id]")
            page.wait_for_timeout(4000)
            _click(page, "[data-testid=invariant-add]")
            page.wait_for_timeout(4000)
            _click(page, "[data-testid=header-counts]")
            page.wait_for_timeout(4000)
            page.close()
            context.close()
            browser.close()
        webm = next(video_dir.glob("*.webm"))
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-i",
                str(webm),
                "-vf",
                "fps=12,scale=1000:-1:flags=lanczos",
                str(frames / "%04d.png"),
            ],
            check=True,
        )
        pngs = sorted(frames.glob("*.png"))
        if not pngs:
            raise SystemExit("ffmpeg produced no frames")
        if shutil.which("gifski"):
            subprocess.run(
                ["gifski", "--fps", "12", "--width", "1000", "-o", str(out), *map(str, pngs)],
                check=True,
            )
        else:
            palette = Path(tmp) / "palette.png"
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-i",
                    str(webm),
                    "-vf",
                    "fps=12,scale=1000:-1:flags=lanczos,palettegen",
                    str(palette),
                ],
                check=True,
            )
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-i",
                    str(webm),
                    "-i",
                    str(palette),
                    "-lavfi",
                    "fps=12,scale=1000:-1:flags=lanczos [x]; [x][1:v] paletteuse",
                    str(out),
                ],
                check=True,
            )
    size = out.stat().st_size
    if size > 8 * 1024 * 1024:
        raise SystemExit(f"{out} is {size} bytes, over 8 MB")
    print(f"wrote {out} ({size} bytes)")


def _click(page, selector: str) -> None:
    locator = page.locator(selector)
    if locator.count() == 0:
        raise SystemExit(f"missing selector {selector}")
    locator.first.click()


if __name__ == "__main__":
    main()
