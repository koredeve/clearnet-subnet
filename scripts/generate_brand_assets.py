"""Generate ClearNet's 512x512 logo and 1600x900 HackQuest banner matching our Swiss Clearing-House palette."""

from __future__ import annotations

import math
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

REPO = Path(__file__).resolve().parent.parent
ASSETS = REPO / "assets"
DL = Path.home() / "Downloads"

BG = (13, 17, 23)        # #0D1117
SURFACE = (20, 27, 36)   # #141B24
ELEV = (27, 36, 48)      # #1B2430
BORDER = (45, 58, 76)
INK = (236, 232, 223)    # #ECE8DF
MUTED = (147, 160, 176)  # #93A0B0
GOLD = (229, 169, 59)    # #E5A93B
TEAL = (56, 178, 172)    # #38B2AC
CRIMSON = (224, 90, 90)  # #E05A5A


def _font(size: int, bold: bool = False, mono: bool = False) -> ImageFont.FreeTypeFont:
    candidates = (
        ["/System/Library/Fonts/Menlo.ttc", "/System/Library/Fonts/SFNSMono.ttf"]
        if mono
        else [
            "/System/Library/Fonts/Supplemental/Arial Bold.ttf" if bold else "/System/Library/Fonts/Supplemental/Arial.ttf",
            "/System/Library/Fonts/Helvetica.ttc",
        ]
    )
    for path in candidates:
        p = Path(path)
        if p.exists():
            try:
                return ImageFont.truetype(str(p), size)
            except OSError:
                pass
    return ImageFont.load_default()


def build_logo(out: Path) -> None:
    s = 512
    img = Image.new("RGB", (s, s), BG)
    draw = ImageDraw.Draw(img)

    # Outer frame
    draw.rounded_rectangle([18, 18, s - 18, s - 18], radius=96, fill=SURFACE, outline=BORDER, width=4)

    cx, cy, r = s // 2, s // 2, 148
    pts = []
    for i in range(6):
        ang = -math.pi / 2 + i * math.pi / 3
        pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    draw.polygon(pts, outline=BORDER, width=4)

    # Gold CoW arc + Teal AMM split arc
    bbox = [cx - 122, cy - 122, cx + 122, cy + 122]
    draw.arc(bbox, start=-140, end=30, fill=GOLD, width=18)
    draw.arc(bbox, start=55, end=205, fill=TEAL, width=18)

    # 6 vertex nodes
    for i, (px, py) in enumerate(pts):
        col = GOLD if i % 2 == 0 else TEAL
        draw.ellipse([px - 14, py - 14, px + 14, py + 14], fill=BG, outline=col, width=5)

    # Center monogram
    draw.ellipse([cx - 72, cy - 72, cx + 72, cy + 72], fill=BG, outline=BORDER, width=3)
    draw.text((cx, cy - 2), "CN", font=_font(76, bold=True), fill=INK, anchor="mm")

    img.save(out)


def build_banner(out: Path) -> None:
    w, h = 1600, 900
    img = Image.new("RGB", (w, h), BG)
    draw = ImageDraw.Draw(img)

    # Subtle ledger lines
    for x in range(100, w, 200):
        draw.line([x, 0, x, h], fill=(22, 29, 40), width=1)
    for y in range(100, h, 150):
        draw.line([0, y, w, y], fill=(22, 29, 40), width=1)

    # Top accent bar
    draw.rectangle([0, 0, w, 8], fill=GOLD)

    # Decorative clearing ring on the right
    cx, cy, r = 1240, 460, 235
    pts = []
    for i in range(6):
        ang = -math.pi / 2 + i * math.pi / 3
        pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    draw.polygon(pts, outline=BORDER, width=3)
    # Cross chords (teal AMM)
    for a, b in [(0, 2), (1, 4), (2, 5), (0, 3)]:
        draw.line([pts[a], pts[b]], fill=TEAL, width=5)
    # CoW arcs (gold)
    bbox = [cx - 178, cy - 178, cx + 178, cy + 178]
    draw.arc(bbox, start=-135, end=25, fill=GOLD, width=12)
    draw.arc(bbox, start=60, end=200, fill=GOLD, width=12)

    labels = ["WETH", "USDC", "WBTC", "USDT", "DAI", "wstETH"]
    for i, (px, py) in enumerate(pts):
        col = GOLD if i in (0, 1, 2) else TEAL
        draw.ellipse([px - 44, py - 44, px + 44, py + 44], fill=SURFACE, outline=col, width=4)
        draw.text((px, py), labels[i], font=_font(20, bold=True, mono=True), fill=INK, anchor="mm")

    draw.rounded_rectangle([cx - 115, cy - 40, cx + 115, cy + 40], radius=12, fill=BG, outline=GOLD, width=3)
    draw.text((cx, cy - 12), "COW NETTED", font=_font(16, mono=True), fill=MUTED, anchor="mm")
    draw.text((cx, cy + 16), "$219,825", font=_font(28, bold=True, mono=True), fill=GOLD, anchor="mm")

    # Left text lockup
    draw.rounded_rectangle([96, 128, 636, 178], radius=6, fill=ELEV, outline=GOLD, width=2)
    draw.ellipse([118, 147, 130, 159], fill=GOLD)
    draw.text((144, 141), "2026 BITTENSOR HACKATHON  ·  TRACK 1", font=_font(18, bold=True, mono=True), fill=GOLD)

    draw.text((96, 224), "CLEARNET", font=_font(104, bold=True), fill=INK)
    draw.text((100, 355), "Decentralized Batch-Auction", font=_font(40, bold=True), fill=TEAL)
    draw.text((100, 408), "Clearing Solver Subnet", font=_font(40, bold=True), fill=TEAL)

    draw.text((100, 496), "Zero-LLM deterministic AMM math across Uniswap V2,", font=_font(26), fill=MUTED)
    draw.text((100, 534), "multi-tick V3, Curve StableSwap & CoW netting rings.", font=_font(26), fill=MUTED)

    # Bottom KPI strip
    stats = [
        ("+$6,892", "AVG EXCESS SURPLUS", GOLD),
        ("3 / 3", "ATTACKERS SLASHED", CRIMSON),
        ("1 / k^1.5", "SYBIL COPY PENALTY", TEAL),
    ]
    for i, (val, lbl, col) in enumerate(stats):
        x0 = 100 + i * 275
        y0 = 640
        draw.rounded_rectangle([x0, y0, x0 + 245, y0 + 118], radius=8, fill=SURFACE, outline=BORDER, width=2)
        draw.rectangle([x0, y0, x0 + 245, y0 + 5], fill=col)
        draw.text((x0 + 22, y0 + 28), val, font=_font(34, bold=True, mono=True), fill=col)
        draw.text((x0 + 22, y0 + 78), lbl, font=_font(14, bold=True, mono=True), fill=MUTED)

    draw.text(
        (100, 818),
        "Bittensor SDK v11.3.17  ·  github.com/koredeve/clearnet-subnet",
        font=_font(20, mono=True),
        fill=MUTED,
    )
    img.save(out)


def main() -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)
    logo = ASSETS / "clearnet-logo.png"
    banner = ASSETS / "clearnet-banner.png"
    build_logo(logo)
    build_banner(banner)
    (DL / "clearnet-logo.png").write_bytes(logo.read_bytes())
    (DL / "clearnet-banner.png").write_bytes(banner.read_bytes())
    print(f"Generated {logo} ({logo.stat().st_size} B) and {banner} ({banner.stat().st_size} B)")


if __name__ == "__main__":
    main()
