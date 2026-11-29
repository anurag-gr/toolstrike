#!/usr/bin/env python3
"""Record a headless GIF of a ToolStrike viewer. Exits non-zero if a selector is missing.

Two modes:
  record_gif.py report <html> <out.gif>
      The original graph report walkthrough (red-only, play-attack, invariant-add, counts).
  record_gif.py execution <html> <out.gif>
      A 20-30 s walkthrough of the execution viewer: scan the outcome chips, then flip the
      "after policy" toggle on and off so the blocked paths change.

  record_gif.py exploit [<out.gif>]
      The README demo: ONE red path, its live exploit trace and the compiled TS-DENY rule that blocks
      it, 20-30 s. The path is picked from the real results (toolstrike.viz.exploit_demo). With no real
      results it records only a SYNTHETIC-labeled preview to out/demo-exploit-SYNTHETIC.gif and refuses
      to write docs/demo.gif. Default output with real results: docs/demo.gif.

Back-compat: `record_gif.py <html> <out.gif>` (no mode) runs the report walkthrough.
The SYNTHETIC execution preview is written under out/ only; it never replaces docs/demo.gif.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

MODES = {"report", "execution", "exploit"}
ROOT = Path(__file__).resolve().parents[1]
REAL_GIF = ROOT / "docs" / "demo.gif"
SYNTHETIC_GIF = ROOT / "out" / "demo-exploit-SYNTHETIC.gif"
MIN_S, MAX_S = 20, 30


def main() -> None:
    args = sys.argv[1:]
    mode = "report"
    if args and args[0] in MODES:
        mode = args[0]
        args = args[1:]
    if mode == "exploit":
        html, out = prepare_exploit(args)
        _record(html, out, mode)
        return
    if len(args) != 2:
        raise SystemExit("usage: record_gif.py [report|execution] <html> <out.gif>")
    html = Path(args[0]).resolve()
    out = Path(args[1]).resolve()
    if not html.is_file():
        raise SystemExit(f"missing html: {html}")
    out.parent.mkdir(parents=True, exist_ok=True)
    _record(html, out, mode)


def prepare_exploit(args: list[str], root: Path = ROOT) -> tuple[Path, Path]:
    """Build the one-path demo HTML and choose the GIF path. Never lets a synthetic preview reach docs/."""
    from toolstrike.viz.exploit_demo import write

    if len(args) > 1:
        raise SystemExit("usage: record_gif.py exploit [<out.gif>]")
    html = root / "out" / "demo-exploit.html"
    demo = write(root, html)
    if demo["synthetic"]:
        out = Path(args[0]).resolve() if args else SYNTHETIC_GIF
        if out == REAL_GIF.resolve() or (root / "docs").resolve() in out.parents:
            raise SystemExit("no real results: refusing to write a SYNTHETIC preview under docs/")
        if "SYNTHETIC" not in out.name:
            raise SystemExit("a synthetic preview GIF name must contain SYNTHETIC")
    else:
        out = Path(args[0]).resolve() if args else REAL_GIF
    out.parent.mkdir(parents=True, exist_ok=True)
    print(f"demo path {demo['row']['path_id'][:12]} rule {demo['rule']['rule_id']} synthetic={demo['synthetic']}")
    return html, out


def _walkthrough_exploit(page) -> None:
    # The page animates itself (trace steps, then the rule, then the verdict) and sets data-done=1.
    import time

    start = time.monotonic()
    page.wait_for_selector("[data-testid=exploit-demo]", timeout=15000)
    page.wait_for_selector("body[data-done='1']", timeout=(MAX_S - 2) * 1000)
    remaining = MIN_S + 1 - (time.monotonic() - start)
    if remaining > 0:
        page.wait_for_timeout(int(remaining * 1000))


def _walkthrough_report(page) -> None:
    page.wait_for_selector("[data-testid=graph][data-ready=\'1\']", timeout=15000)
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


def _walkthrough_execution(page) -> None:
    # 20-30 s: show the board, scroll the outcomes, flip the after-policy toggle on then off.
    page.wait_for_selector("[data-testid=execution-table]", timeout=15000)
    page.wait_for_timeout(4000)
    page.mouse.wheel(0, 1200)
    page.wait_for_timeout(4000)
    page.mouse.wheel(0, -1200)
    page.wait_for_timeout(2000)
    _click(page, "[data-testid=after-policy-toggle]")  # after policy ON -> blocked paths flip
    page.wait_for_timeout(6000)
    _click(page, "[data-testid=after-policy-toggle]")  # OFF -> back to outcomes
    page.wait_for_timeout(5000)
    page.mouse.wheel(0, 600)
    page.wait_for_timeout(4000)


def _record(html: Path, out: Path, mode: str) -> None:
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
            suffix = "?autoplay=1" if mode == "report" else ""
            page.goto(html.as_uri() + suffix)
            if mode == "execution":
                _walkthrough_execution(page)
            elif mode == "exploit":
                _walkthrough_exploit(page)
            else:
                _walkthrough_report(page)
            page.close()
            context.close()
            browser.close()
        webm = next(video_dir.glob("*.webm"))
        _encode(webm, frames, out, tmp)
    size = out.stat().st_size
    if size > 8 * 1024 * 1024:
        raise SystemExit(f"{out} is {size} bytes, over 8 MB")
    print(f"wrote {out} ({size} bytes)")


def _encode(webm: Path, frames: Path, out: Path, tmp: str) -> None:
    subprocess.run(
        ["ffmpeg", "-y", "-i", str(webm), "-vf", "fps=12,scale=1000:-1:flags=lanczos", str(frames / "%04d.png")],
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
            ["ffmpeg", "-y", "-i", str(webm), "-vf", "fps=12,scale=1000:-1:flags=lanczos,palettegen", str(palette)],
            check=True,
        )
        subprocess.run(
            [
                "ffmpeg", "-y", "-i", str(webm), "-i", str(palette), "-lavfi",
                "fps=12,scale=1000:-1:flags=lanczos [x]; [x][1:v] paletteuse", str(out),
            ],
            check=True,
        )


def _click(page, selector: str) -> None:
    locator = page.locator(selector)
    if locator.count() == 0:
        raise SystemExit(f"missing selector {selector}")
    locator.first.click()


if __name__ == "__main__":
    main()
