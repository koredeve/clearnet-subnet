"""Build ClearNet's 1920x1080 30fps narrated Checkpoint #2 demo/pitch MP4."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys

from PIL import Image, ImageDraw, ImageFont

REPO = Path(__file__).resolve().parent.parent
SCRATCH = Path("/Users/mac/.gemini/antigravity/brain/8de0b9b8-4057-4d84-aa53-bcecab6cd9d2/scratch")
OUT_REPO = REPO / "data" / "clearnet-demo-draft.mp4"
OUT_DOWNLOADS = Path.home() / "Downloads" / "clearnet-demo-draft.mp4"

W, H = 1920, 1080
BG = (13, 17, 23)        # #0D1117
SURFACE = (20, 27, 36)   # #141B24
ELEV = (27, 36, 48)      # #1B2430
BORDER = (39, 50, 66)    # #273242
INK = (236, 232, 223)    # #ECE8DF
MUTED = (147, 160, 176)  # #93A0B0
GOLD = (229, 169, 59)    # #E5A93B
TEAL = (56, 178, 172)    # #38B2AC
CRIMSON = (224, 90, 90)  # #E05A5A


def _load_font(size: int, bold: bool = False, mono: bool = False) -> ImageFont.FreeTypeFont:
    candidates = (
        [
            "/System/Library/Fonts/Menlo.ttc",
            "/System/Library/Fonts/SFNSMono.ttf",
            "/Library/Fonts/Courier New Bold.ttf" if bold else "/Library/Fonts/Courier New.ttf",
        ]
        if mono
        else [
            "/System/Library/Fonts/Supplemental/Arial Bold.ttf" if bold else "/System/Library/Fonts/Supplemental/Arial.ttf",
            "/System/Library/Fonts/Helvetica.ttc",
            "/System/Library/Fonts/SFNS.ttf",
        ]
    )
    for path in candidates:
        p = Path(path)
        if p.exists():
            try:
                return ImageFont.truetype(str(p), size)
            except OSError:
                continue
    return ImageFont.load_default()


def _draw_ribbon(draw: ImageDraw.ImageDraw, tag: str, title: str, accent: tuple[int, int, int]) -> None:
    draw.rectangle([0, 0, W, 82], fill=SURFACE)
    draw.line([0, 82, W, 82], fill=accent, width=3)
    draw.ellipse([54, 34, 70, 50], fill=accent)
    draw.text((88, 25), tag, font=_load_font(22, bold=True, mono=True), fill=accent)
    draw.text((400, 23), title, font=_load_font(28, bold=True), fill=INK)
    draw.text((W - 390, 28), "github.com/koredeve/clearnet-subnet", font=_load_font(19, mono=True), fill=MUTED)


def make_frame_01_intro(out: Path) -> None:
    img = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(img)

    # Subtle structural ledger grid
    for x in range(120, W, 240):
        draw.line([x, 0, x, H], fill=(22, 29, 39), width=1)
    for y in range(120, H, 180):
        draw.line([0, y, W, y], fill=(22, 29, 39), width=1)

    # Top badge
    draw.rounded_rectangle([120, 120, 720, 176], radius=6, fill=ELEV, outline=GOLD, width=2)
    draw.ellipse([146, 141, 160, 155], fill=GOLD)
    draw.text(
        (176, 134),
        "2026 BITTENSOR GLOBAL HACKATHON  ·  TRACK 1",
        font=_load_font(20, bold=True, mono=True),
        fill=GOLD,
    )

    draw.text((120, 240), "CLEARNET", font=_load_font(118, bold=True), fill=INK)
    draw.text(
        (124, 385),
        "Decentralized Batch-Auction & Concentrated-Liquidity",
        font=_load_font(44, bold=True),
        fill=TEAL,
    )
    draw.text(
        (124, 444),
        "Clearing Solver Subnet on Bittensor v11",
        font=_load_font(44, bold=True),
        fill=TEAL,
    )

    draw.text(
        (124, 540),
        "Zero-LLM deterministic verification across Uniswap V2, multi-tick V3,",
        font=_load_font(29),
        fill=MUTED,
    )
    draw.text(
        (124, 582),
        "Curve StableSwap, and peer-to-peer CoW netting rings.",
        font=_load_font(29),
        fill=MUTED,
    )

    # 3 crisp metric cards at bottom
    cards = [
        ("0 COMPETITORS", "Only deterministic DEX clearing\nsolver subnet in Track 1", GOLD),
        ("100% VERIFIED MATH", "Exact integer conservation +\nsequential pool replay", TEAL),
        ("ANTI-SYBIL CLUSTER-CAP", "Broad equivalence cluster + WTA\nroute cap + 1/g^1.5 top-routing tie", CRIMSON),
    ]
    cw = 520
    gap = 55
    for idx, (head, body, col) in enumerate(cards):
        x0 = 120 + idx * (cw + gap)
        y0 = 700
        draw.rounded_rectangle([x0, y0, x0 + cw, y0 + 210], radius=8, fill=SURFACE, outline=BORDER, width=2)
        draw.rectangle([x0, y0, x0 + cw, y0 + 6], fill=col)
        draw.text((x0 + 34, y0 + 38), head, font=_load_font(28, bold=True, mono=True), fill=col)
        draw.multiline_text((x0 + 34, y0 + 96), body, font=_load_font(25), fill=INK, spacing=10)

    draw.text(
        (124, 975),
        "Bittensor SDK v11.3.17  ·  Checkpoint #2 First Draft  ·  github.com/koredeve/clearnet-subnet",
        font=_load_font(22, mono=True),
        fill=MUTED,
    )
    img.save(out)


def make_frame_from_screenshot(shot_path: Path, out: Path, tag: str, title: str, accent: tuple[int, int, int], crop_bottom: bool = False) -> None:
    canvas = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(canvas)
    shot = Image.open(shot_path).convert("RGB")
    if crop_bottom:
        # Take lower 1080px of full-page screenshot (Red-Team feed + Leaderboard)
        sh = shot.height
        y0 = max(0, sh - 1080)
        shot = shot.crop((0, y0, shot.width, sh))
    # Fit inside area below 82px ribbon with clean margins
    box_w, box_h = W - 64, H - 118
    shot.thumbnail((box_w, box_h), Image.Resampling.LANCZOS)
    px = (W - shot.width) // 2
    py = 82 + (H - 82 - shot.height) // 2
    draw.rounded_rectangle([px - 2, py - 2, px + shot.width + 2, py + shot.height + 2], radius=6, outline=BORDER, width=2)
    canvas.paste(shot, (px, py))
    _draw_ribbon(draw, tag, title, accent)
    canvas.save(out)


def make_frame_04_proof(out: Path) -> None:
    img = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(img)
    _draw_ribbon(draw, "VERIFIED PROOF", "Test Suite, 20-Round Benchmark & Bittensor v11 Pre-Flight", TEAL)

    # Left panel: Benchmark table
    draw.rounded_rectangle([70, 125, 1210, 995], radius=10, fill=SURFACE, outline=BORDER, width=2)
    draw.text((106, 158), "20-ROUND LIVE-PRICE TOURNAMENT  (scripts/run_benchmark.py)", font=_load_font(22, bold=True, mono=True), fill=GOLD)
    draw.text((106, 198), "Live CoinGecko: WETH=$1,563.23  WBTC=$49,290.00  Avg Baseline=$20,362.82", font=_load_font(18, mono=True), fill=MUTED)

    rows = [
        ("UID  SOLVER                V/S    EXCESS SURPLUS   COW VOL     WEIGHT", MUTED, True),
        ("----------------------------------------------------------------------", BORDER, False),
        (" 2   cow_ring_hybrid      20/0      +$6,698.92      $83,071    0.5225", GOLD, True),
        (" 1   multipool_split      20/0      +$6,600.51           $0    0.3539", TEAL, False),
        (" 6   sybil_split_copy_a   20/0      +$6,600.51           $0    0.0201*", MUTED, False),
        (" 7   sybil_split_copy_b   20/0      +$6,600.51           $0    0.1034*", MUTED, False),
        (" 8   sybil_split_copy_c   20/0      +$6,600.51           $0    0.0000*", MUTED, False),
        (" 0   baseline_greedy      20/0          +$0.00           $0    0.0000", MUTED, False),
        (" 3   attack_conservation   0/20         +$0.00           $0    0.0000", CRIMSON, False),
        (" 4   attack_double_spend   1/19         +$0.00           $0    0.0000", CRIMSON, False),
        (" 5   attack_tamper_reveal  0/20         +$0.00           $0    0.0000", CRIMSON, False),
    ]
    y = 260
    for text, color, is_bold in rows:
        draw.text((106, y), text, font=_load_font(21, bold=is_bold, mono=True), fill=color)
        y += 52

    draw.text(
        (106, 855),
        "* UIDs 1,6,7,8 cluster k=4: WTA route rep per round; cluster EMA total = 0.4775 (cap).",
        font=_load_font(19, mono=True),
        fill=GOLD,
    )
    draw.text(
        (106, 895),
        "Subtensor u16 weights: [23194, 34245, 1320, 6776]  sum = 1.000000",
        font=_load_font(19, mono=True),
        fill=TEAL,
    )

    # Right panel: pytest + Testnet v11
    draw.rounded_rectangle([1250, 125, 1850, 535], radius=10, fill=SURFACE, outline=BORDER, width=2)
    draw.text((1286, 158), "AUTOMATED VERIFICATION", font=_load_font(22, bold=True, mono=True), fill=TEAL)
    checks = [
        "PASS  amm_math + verifier + gateway",
        "PASS  mechanism + security regressions",
        "PASS  e2e red-team + stress + audit",
        "------------------------------",
        "63/63 passed · 0 failed",
        "dashboard tsc + vite build OK",
        "GitHub Actions CI workflow present",
    ]
    cy = 216
    for line in checks:
        col = TEAL if line.startswith("PASS") or "63/63" in line or "OK" in line else BORDER
        draw.text((1286, cy), line, font=_load_font(20, mono=True), fill=col)
        cy += 38

    draw.rounded_rectangle([1250, 570, 1850, 995], radius=10, fill=SURFACE, outline=GOLD, width=2)
    draw.text((1286, 604), "BITTENSOR v11 TESTNET STATUS", font=_load_font(22, bold=True, mono=True), fill=GOLD)
    net_lines = [
        ("SDK: bittensor 11.3.17", INK),
        ("Network: test (live RPC)", INK),
        ("NetUID 776 active · 3 neurons", TEAL),
        ("2 ServeAxon announcements", TEAL),
        ("Miners UID 1 / UID 2", INK),
        ("SetWeights 8735675-0007 submitted", GOLD),
        ("Reveal timelocked 05:13:03 UTC", GOLD),
        ("Applied weights still previous set", MUTED),
        ("Miner endpoints: local NAT", MUTED),
    ]
    ny = 660
    for txt, col in net_lines:
        draw.text((1286, ny), txt, font=_load_font(20, mono=True), fill=col)
        ny += 35

    img.save(out)


def make_frame_05_gtm(out: Path) -> None:
    img = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(img)
    _draw_ribbon(draw, "GO-TO-MARKET", "Solver-as-a-Subnet Revenue Beyond Emissions", GOLD)

    draw.text((120, 165), "Path to Sustainable Subnet Revenue", font=_load_font(54, bold=True), fill=INK)
    draw.text(
        (120, 240),
        "Aligned incentives: zero fee unless ClearNet beats the partner's single-hop baseline quote.",
        font=_load_font(27),
        fill=MUTED,
    )

    pillars = [
        ("1. SURPLUS-SHARE API", "Partner wallets & DEX aggregators\ncall POST /v1/solve and share\n10–20% of positive excess surplus.", GOLD),
        ("2. ILLUSTRATIVE SCALE", "$10M/day cleared batch flow at\n15 bps excess surplus = $15k/day.\n15% take rate ≈ $820K ARR.", TEAL),
        ("3. 90-DAY ROADMAP", "Testnet NetUID 776 live ->\nShadow CoW Swap auctions ->\nMainnet + dTAO buybacks.", INK),
    ]
    cw = 520
    gap = 60
    for i, (head, body, col) in enumerate(pillars):
        x0 = 120 + i * (cw + gap)
        y0 = 335
        draw.rounded_rectangle([x0, y0, x0 + cw, y0 + 275], radius=10, fill=SURFACE, outline=BORDER, width=2)
        draw.rectangle([x0, y0, x0 + cw, y0 + 6], fill=col)
        draw.text((x0 + 34, y0 + 40), head, font=_load_font(25, bold=True, mono=True), fill=col)
        draw.multiline_text((x0 + 34, y0 + 102), body, font=_load_font(25), fill=INK, spacing=12)

    draw.rounded_rectangle([120, 685, 1800, 915], radius=10, fill=ELEV, outline=GOLD, width=2)
    draw.text((160, 725), "OPEN-SOURCE REPOSITORY & DOCUMENTATION", font=_load_font(22, bold=True, mono=True), fill=GOLD)
    draw.text((160, 772), "https://github.com/koredeve/clearnet-subnet", font=_load_font(40, bold=True, mono=True), fill=INK)
    draw.text(
        (160, 840),
        "README.md   ·   docs/INCENTIVE_MECHANISM.md   ·   docs/GTM_PITCH.md   ·   docs/DEMO_SCRIPT.md",
        font=_load_font(22, mono=True),
        fill=TEAL,
    )
    img.save(out)


def _synth_audio(text: str, out_aiff: Path, out_wav: Path) -> float:
    subprocess.run(["say", "-v", "Daniel", "-r", "180", "-o", str(out_aiff), text], check=True)
    # Pad 0.7s silence at end and convert to 48kHz stereo PCM WAV
    subprocess.run(
        [
            "ffmpeg", "-y", "-i", str(out_aiff),
            "-af", "apad=pad_dur=0.75",
            "-ar", "48000", "-ac", "2",
            str(out_wav),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    probe = subprocess.check_output(
        [
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(out_wav),
        ],
        text=True,
    ).strip()
    return float(probe)


def main() -> None:
    shot_hero = SCRATCH / "shot_hero.png"
    shot_full = SCRATCH / "shot_full.png"
    if not shot_hero.exists() or not shot_full.exists():
        raise SystemExit(f"Missing dashboard screenshots in {SCRATCH}")

    slides = [
        (
            "frame_01_intro.png",
            lambda p: make_frame_01_intro(p),
            "Every on-chain swap across fragmented Uniswap V2, concentrated V3 ticks, and Curve pools loses real money to slippage and permissioned solver cartels. ClearNet turns optimal batch-auction clearing into an open, mathematically verifiable Bittensor subnet on Track 1.",
        ),
        (
            "frame_02_topology.png",
            lambda p: make_frame_from_screenshot(
                shot_hero, p, "LIVE CLEARING FLOOR", "CoW Ring Netting + V2 / V3 / Curve Split Routing", GOLD, crop_bottom=False
            ),
            "Here is the live ClearNet Clearing Floor dashboard running against our FastAPI gateway. Gold arcs show peer-to-peer Coincidence-of-Wants netting across opposing pairs and three-way rings with zero AMM fees. Teal chords split remaining whale orders across Uniswap V2, multi-tick V3, and Curve StableSwap pools.",
        ),
        (
            "frame_03_redteam.png",
            lambda p: make_frame_from_screenshot(
                shot_full, p, "ANTI-GAMING & WEIGHTS", "Live Red-Team Slashing & 9-Miner Leaderboard", CRIMSON, crop_bottom=True
            ),
            "Every miner signs commit and reveal payloads with a real Bittensor sr25519 hotkey. In the Red-Team Defense Feed and Leaderboard, conservation cheaters, double-spend pool attackers, and single-wei reveal tampers are all slashed to zero weight. Sybil clones are caught by broad economic-equivalence clustering and bounded by a winner-take-all routing-group cap: exact copies and inferior variants receive zero, distinct top routings share at most a capped one-over-g-to-the-1.5 allocation, and aggregate cluster weight never exceeds one best solver.",
        ),
        (
            "frame_04_proof.png",
            lambda p: make_frame_04_proof(p),
            "Across our 20-round live-price benchmark, the CoW hybrid solver captured over 83 thousand dollars in average CoW volume and earned 0.5225 weight, while all three attackers scored zero and the four-UID split cluster stayed capped at 0.4775 aggregate EMA. All 63 automated pytest tests pass and our dashboard builds cleanly. On Bittensor Testnet, NetUID 776 is live with three neurons and two ServeAxon miners; the live HTTP round submitted SetWeights commit 8735675-0007, timelocked for reveal at 05:13 UTC.",
        ),
        (
            "frame_05_gtm.png",
            lambda p: make_frame_05_gtm(p),
            "Commercially, wallets and DEX aggregators call our solve API and share 10 to 20 percent of positive excess surplus above baseline—a direct revenue path beyond emissions. Explore the full open-source repository and math spec at github dot com slash koredeve slash clearnet-subnet.",
        ),
    ]

    seg_mp4s: list[Path] = []
    for idx, (fname, renderer, script_text) in enumerate(slides, start=1):
        img_path = SCRATCH / fname
        renderer(img_path)
        aiff_path = SCRATCH / f"voice_{idx:02d}.aiff"
        wav_path = SCRATCH / f"voice_{idx:02d}.wav"
        dur = _synth_audio(script_text, aiff_path, wav_path)
        seg_path = SCRATCH / f"seg_{idx:02d}.mp4"
        subprocess.run(
            [
                "ffmpeg", "-y",
                "-loop", "1", "-framerate", "30", "-t", f"{dur:.3f}", "-i", str(img_path),
                "-i", str(wav_path),
                "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2",
                "-shortest",
                str(seg_path),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        seg_mp4s.append(seg_path)
        print(f"Rendered {seg_path.name} ({dur:.2f}s)")

    concat_txt = SCRATCH / "concat.txt"
    concat_txt.write_text("\n".join(f"file '{p}'" for p in seg_mp4s) + "\n", encoding="utf-8")

    OUT_REPO.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "concat", "-safe", "0", "-i", str(concat_txt),
            "-c:v", "libx264", "-preset", "medium", "-crf", "21", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2",
            "-movflags", "+faststart",
            str(OUT_REPO),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    OUT_DOWNLOADS.write_bytes(OUT_REPO.read_bytes())
    size_mb = OUT_REPO.stat().st_size / (1024 * 1024)
    print(f"Saved {OUT_REPO} ({size_mb:.2f} MB) and copy in {OUT_DOWNLOADS}")


if __name__ == "__main__":
    main()
