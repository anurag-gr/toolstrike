#!/usr/bin/env python3
"""Generate docs/social-preview.png (1280x640) for the repo. Needs Pillow (not a runtime dependency).

  python3 scripts/make_social_preview.py

No result numbers are drawn until results exist. When they do, add them from results/*.json here,
never by hand. GitHub has no public API for uploading it: set it in Settings > Social preview.
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
W, H = 1280, 640
FONTS = "/usr/share/fonts/truetype/dejavu/"

CARD = {'title': 'ToolStrike',
 'accent': '#d32f2f',
 'accent_text': '#ff7b72',
 'tagline': 'Map every tool-call path. Then attack it.',
 'bullets': ['Static prompt-injection risk score for every agent / MCP tool chain',
             'Live attack runs on AgentDojo with a local Qwen3 (Ollama)',
             'Confirmed paths compiled into a deny policy the guard enforces'],
 'box_title': 'Pre-registered: does the static score predict real exploits?',
 'box_lines': ['AUROC + exploit rates with 95% CIs, all from results files',
               'OWASP Agentic Top 10 and MCP Top 10 mapping'],
 'footer': 'github.com/anurag-gr/toolstrike  ·  part of the $1,200-laptop safe-agent project'}


def font(name, size):
    return ImageFont.truetype(FONTS + name, size)


def main():
    img = Image.new("RGB", (W, H), "#0d1117")
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, 10], fill=CARD["accent"])
    d.text((70, 62), CARD["title"], font=font("DejaVuSans-Bold.ttf", 76), fill="#f0f6fc")
    d.text((70, 168), CARD["tagline"], font=font("DejaVuSans-Bold.ttf", 38), fill=CARD["accent_text"])
    y = 238
    for b in CARD["bullets"]:
        d.text((70, y), "• " + b, font=font("DejaVuSans.ttf", 27), fill="#c9d1d9")
        y += 40
    d.rounded_rectangle([70, 396, W - 70, 574], radius=14, fill="#161b22", outline="#30363d", width=2)
    d.text((100, 418), CARD["box_title"], font=font("DejaVuSans-Bold.ttf", 25), fill="#f0f6fc")
    yy = 466
    for line in CARD["box_lines"]:
        d.text((100, yy), line, font=font("DejaVuSans.ttf", 25), fill="#c9d1d9")
        yy += 44
    d.text((70, 596), CARD["footer"], font=font("DejaVuSansMono.ttf", 18), fill="#8b949e")
    out = ROOT / "docs" / "social-preview.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    print("wrote", out.relative_to(ROOT))


if __name__ == "__main__":
    main()
