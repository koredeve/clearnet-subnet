"""Build ClearNet's 1920x1080 30fps live-action Version 4 demo/pitch MP4."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess

from PIL import Image, ImageDraw, ImageFont

REPO = Path(__file__).resolve().parent.parent
DEFAULT_WORK_DIR = Path(os.environ.get("CLEARNET_DEMO_WORK_DIR", REPO / ".demo_work"))
DEFAULT_EDGE_TTS = os.environ.get("EDGE_TTS_BIN", "")
OUT_REPO = REPO / "data" / "clearnet-demo-v4.mp4"

W, H = 1920, 1080
FADE_SEC = 0.45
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
    draw.text((430, 23), title, font=_load_font(28, bold=True), fill=INK)
    draw.text((W - 410, 28), "github.com/koredeve/clearnet-subnet", font=_load_font(19, mono=True), fill=MUTED)


def make_frame_01_intro(out: Path) -> None:
    img = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(img)

    for x in range(120, W, 240):
        draw.line([x, 0, x, H], fill=(22, 29, 39), width=1)
    for y in range(120, H, 180):
        draw.line([0, y, W, y], fill=(22, 29, 39), width=1)

    draw.rounded_rectangle([120, 120, 1055, 176], radius=6, fill=ELEV, outline=GOLD, width=2)
    draw.ellipse([146, 141, 160, 155], fill=GOLD)
    draw.text(
        (176, 135),
        "2026 BITTENSOR GLOBAL HACKATHON  ·  TRACK 1  ·  LIVE ON TESTNET NETUID 776",
        font=_load_font(19, bold=True, mono=True),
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
        "Open competition across Uniswap V2, multi-tick V3, Curve StableSwap,",
        font=_load_font(29),
        fill=MUTED,
    )
    draw.text(
        (124, 582),
        "and peer-to-peer CoW rings—verified deterministically with zero LLM judges.",
        font=_load_font(29),
        fill=MUTED,
    )

    cards = [
        ("LIVE TESTNET NETUID 776", "Active · 3 neurons · Applied\nSetWeights (8735675-0007)", GOLD),
        ("DETERMINISTIC VERIFIER", "Integer conservation, DFS cycle\nban & cluster-WTA Sybil defense", TEAL),
        ("LIVE ARBITRUM SEPOLIA", "ClearNetSettlement 0xc6b85C7e\n+ attested V3 swap (21 Foundry)", CRIMSON),
    ]
    cw = 520
    gap = 55
    for idx, (head, body, col) in enumerate(cards):
        x0 = 120 + idx * (cw + gap)
        y0 = 700
        draw.rounded_rectangle([x0, y0, x0 + cw, y0 + 210], radius=8, fill=SURFACE, outline=BORDER, width=2)
        draw.rectangle([x0, y0, x0 + cw, y0 + 6], fill=col)
        draw.text((x0 + 34, y0 + 38), head, font=_load_font(25, bold=True, mono=True), fill=col)
        draw.multiline_text((x0 + 34, y0 + 96), body, font=_load_font(23), fill=INK, spacing=10)

    draw.text(
        (124, 975),
        "Bittensor SDK v11.3.17  ·  101 Pytest + 21 Foundry Passing  ·  clearnet-subnet.vercel.app",
        font=_load_font(22, mono=True),
        fill=MUTED,
    )
    img.save(out)


def make_frame_from_screenshot(
    shot_path: Path,
    out: Path,
    tag: str,
    title: str,
    accent: tuple[int, int, int],
    crop_box: tuple[int, int, int, int] | None = None,
    corner_pill: str | None = None,
) -> None:
    canvas = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(canvas)
    shot = Image.open(shot_path).convert("RGB")
    if crop_box is not None:
        left, top, right, bottom = crop_box
        shot = shot.crop((max(0, left), max(0, top), min(shot.width, right), min(shot.height, bottom)))
    box_w, box_h = W - 64, H - 118
    shot.thumbnail((box_w, box_h), Image.Resampling.LANCZOS)
    px = (W - shot.width) // 2
    py = 82 + (H - 82 - shot.height) // 2
    draw.rounded_rectangle([px - 2, py - 2, px + shot.width + 2, py + shot.height + 2], radius=6, outline=BORDER, width=2)
    canvas.paste(shot, (px, py))
    _draw_ribbon(draw, tag, title, accent)
    if corner_pill:
        bx0, by0, bx1, by1 = W - 430, 102, W - 46, 144
        draw.rounded_rectangle([bx0, by0, bx1, by1], radius=6, fill=ELEV, outline=GOLD, width=2)
        draw.ellipse([bx0 + 14, by0 + 14, bx0 + 26, by0 + 26], fill=TEAL)
        draw.text((bx0 + 38, by0 + 10), corner_pill, font=_load_font(18, bold=True, mono=True), fill=GOLD)
    canvas.save(out)


def make_frame_04_testnet(out: Path) -> None:
    img = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(img)
    _draw_ribbon(draw, "LIVE TESTNET PROOF", "20-Round Benchmark, Terminal Chain Proof & Dual-Validator Match", TEAL)

    # Left panel: Benchmark table
    draw.rounded_rectangle([70, 125, 1210, 995], radius=10, fill=SURFACE, outline=BORDER, width=2)
    draw.text((106, 158), "20-ROUND LIVE-PRICE TOURNAMENT  (scripts/run_benchmark.py)", font=_load_font(22, bold=True, mono=True), fill=GOLD)
    draw.text((106, 198), "Live CoinGecko: WETH=$1,589.15  WBTC=$49,532.00  Avg Baseline=$20,362.90", font=_load_font(18, mono=True), fill=MUTED)

    rows = [
        ("UID  SOLVER                V/S    EXCESS SURPLUS   COW VOL     WEIGHT", MUTED, True),
        ("----------------------------------------------------------------------", BORDER, False),
        (" 2   cow_ring_hybrid      20/0      +$6,691.59      $83,071    0.5301", GOLD, True),
        (" 1   multipool_split      20/0      +$6,593.14           $0    0.0743", TEAL, False),
        (" 6   sybil_split_copy_a   20/0      +$6,593.14           $0    0.0114*", MUTED, False),
        (" 7   sybil_split_copy_b   20/0      +$6,593.14           $0    0.2230*", MUTED, False),
        (" 8   sybil_split_copy_c   20/0      +$6,593.14           $0    0.1612*", MUTED, False),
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
        "* UIDs 1,6,7,8 cluster k=4: one cluster-WTA winner per round; aggregate EMA = 0.4699.",
        font=_load_font(19, mono=True),
        fill=GOLD,
    )
    draw.text(
        (106, 895),
        "Subtensor u16 weights: [4869, 34742, 748, 14613, 10563]  sum = 65,535 (1.000000)",
        font=_load_font(19, mono=True),
        fill=TEAL,
    )

    # Right top panel: Terminal output of verify_live_testnet.py --require-applied
    draw.rounded_rectangle([1250, 125, 1850, 585], radius=10, fill=SURFACE, outline=GOLD, width=2)
    draw.text((1282, 156), "$ verify_live_testnet --require-applied", font=_load_font(19, bold=True, mono=True), fill=GOLD)
    net_lines = [
        ("netuid: 776 (test · Bittensor 11.3.17)", INK),
        ("RegisterSubnet: Blk 8,733,479 (8733479-6)", INK),
        ("ServeAxon UID 1: 8735407-0006", MUTED),
        ("ServeAxon UID 2: 8735410-0006", MUTED),
        ("round: sn776_blk8735670 · base $20,706.70", INK),
        ("extrinsic: 8735675-0007 (Blk 8,735,674)", GOLD),
        ("checked_block: 8,743,359 -> status: applied", TEAL),
        ("applied_weights: {1: 0.51537, 2: 0.48463}", TEAL),
        ("applied_matches_proof_weights: true", TEAL),
        ("pending_commits: []  (exit 0)", TEAL),
    ]
    ny = 208
    for txt, col in net_lines:
        draw.text((1282, ny), txt, font=_load_font(18, mono=True), fill=col)
        ny += 35

    # Right bottom panel: Dual-Validator Consensus & Auth
    draw.rounded_rectangle([1250, 615, 1850, 995], radius=10, fill=SURFACE, outline=TEAL, width=2)
    draw.text((1282, 646), "$ verify_dual_validator_consensus.py", font=_load_font(19, bold=True, mono=True), fill=TEAL)
    dual_lines = [
        ("problem_hash: 6806e46fde532613... (exact)", TEAL),
        ("baseline_surplus_usdc: 18362.925637", INK),
        ("u16_weights_v1: [35197, 30338]", TEAL),
        ("u16_weights_v2: [35197, 30338]", TEAL),
        ("consensus_identical: true", TEAL),
        ("unauthenticated_status: 401", GOLD),
        ("non_allowlisted_validator: 403", CRIMSON),
        ("absent UIDs slashed multiplicatively", MUTED),
    ]
    dy = 696
    for txt, col in dual_lines:
        draw.text((1282, dy), txt, font=_load_font(18, mono=True), fill=col)
        dy += 35

    img.save(out)


def make_frame_05_settlement(out: Path) -> None:
    img = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(img)
    _draw_ribbon(draw, "LIVE EVM SETTLEMENT", "Arbitrum Sepolia Deployed Swap, ClearNetSettlement.sol & Adapters", GOLD)

    # Left panel: Concrete AMM Adapters & Live Arbitrum Sepolia Swap
    draw.rounded_rectangle([70, 125, 935, 995], radius=10, fill=SURFACE, outline=BORDER, width=2)
    draw.rectangle([70, 125, 935, 131], fill=GOLD)
    draw.text((110, 162), "LIVE ARBITRUM SEPOLIA & ADAPTER RAILS", font=_load_font(23, bold=True, mono=True), fill=GOLD)
    left_blocks = [
        ("LIVE TESTNET SETTLEMENT (Chain 421614 · Blk 341117691)", GOLD, [
            "ClearNetSettlement: 0xc6b85C7e163409D5148740896c32BBEa6D31B176",
            "UniswapV3Adapter:   0xB0D055315B29f62607a91a0620408aa0E30e83F9",
            "Attested settleBatch tx: 0x23098e1f6df32d9e1e045d656cc3dbe7...",
            "Swap: 0.001 WETH -> 2.478319 USDC (2.428752 + 0.049567 rescue)",
        ]),
        ("CONCRETE ADAPTERS & SECURITY RAILS", TEAL, [
            "UniswapV2Adapter, UniswapV3Adapter (SwapRouter/02), CurveAdapter",
            "EIP-712 intent verification inside verify_plan() + NonceReplayGuard",
            "scripts/deploy_settlement.py -> local Anvil 7-tx smoke pass",
            "SSRF filter blocks loopback / private / CGNAT / metadata IPs",
        ]),
    ]
    ly = 230
    for heading, hcol, bullets in left_blocks:
        draw.text((110, ly), heading, font=_load_font(18, bold=True, mono=True), fill=hcol)
        ly += 38
        for b in bullets:
            draw.text((126, ly), f"· {b}", font=_load_font(17, mono=True), fill=INK)
            ly += 40
        ly += 48

    draw.rounded_rectangle([110, 745, 895, 945], radius=8, fill=ELEV, outline=GOLD, width=2)
    draw.text((140, 775), "VERIFIABLE ON-CHAIN PROOF", font=_load_font(19, bold=True, mono=True), fill=GOLD)
    draw.text((140, 822), "Bittensor NetUID 776 & Arbitrum Sepolia LIVE.", font=_load_font(19, mono=True), fill=INK)
    draw.text((140, 862), "verify_arbitrum_settlement_proof.py --offline OK", font=_load_font(18, mono=True), fill=TEAL)
    draw.text((140, 898), "Mainnet rollout & separate attester EOA ready.", font=_load_font(18, mono=True), fill=MUTED)

    # Right panel: ClearNetSettlement.sol + Foundry + Pytest + CI
    draw.rounded_rectangle([985, 125, 1850, 995], radius=10, fill=SURFACE, outline=BORDER, width=2)
    draw.rectangle([985, 125, 1850, 131], fill=TEAL)
    draw.text((1025, 162), "ClearNetSettlement.sol · FOUNDRY & CI", font=_load_font(23, bold=True, mono=True), fill=TEAL)
    right_blocks = [
        ("ATTESTED ATOMIC ESCROW (Solidity 0.8.24)", TEAL, [
            "Owner-appointed attester signs exact (round, intents, fills, swaps)",
            "Low-s ECDSA ecrecover + per-signer usedNonces[signer][nonce]",
            "Self-funded balance guard protects stranded pre-existing balances",
            "Enforces deadline, cross-multiplied slippage & reentrancy lock",
        ]),
        ("$ forge test -vvv && pytest -v  (main)", GOLD, [
            "ClearNetSettlement.t.sol: 16 passed, 0 failed",
            "AmmAdapters.t.sol: 5 passed, 0 failed (21 total Foundry)",
            "pytest (incl. audit hardening + Anvil deploy): 101 passed",
            "122 automated tests passing · GitHub Actions CI: GREEN",
        ]),
    ]
    ry = 230
    for heading, hcol, bullets in right_blocks:
        draw.text((1025, ry), heading, font=_load_font(18, bold=True, mono=True), fill=hcol)
        ry += 38
        for b in bullets:
            draw.text((1041, ry), f"· {b}", font=_load_font(18, mono=True), fill=INK)
            ry += 40
        ry += 48

    draw.rounded_rectangle([1025, 745, 1810, 945], radius=8, fill=ELEV, outline=TEAL, width=2)
    draw.text((1055, 775), "VERIFIED AUTOMATED CHECKS", font=_load_font(19, bold=True, mono=True), fill=TEAL)
    draw.text((1055, 822), "101/101 Pytest · 21/21 Foundry · Vite Build OK", font=_load_font(22, bold=True, mono=True), fill=INK)
    draw.text((1055, 872), "GitHub Actions CI Green on main", font=_load_font(19, mono=True), fill=GOLD)

    img.save(out)


def make_frame_06_gtm(out: Path) -> None:
    img = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(img)
    _draw_ribbon(draw, "GO-TO-MARKET", "Aligned Surplus-Share Revenue & Open Links", GOLD)

    draw.text((120, 160), "Path to Sustainable Subnet Revenue", font=_load_font(54, bold=True), fill=INK)
    draw.text(
        (120, 234),
        "Aligned incentives: zero fee unless ClearNet beats the partner's single-hop baseline quote.",
        font=_load_font(27),
        fill=MUTED,
    )

    pillars = [
        ("1. SURPLUS-SHARE API", "Partner wallets & DEX aggregators\ncall POST /v1/solve and share\n10–20% of positive excess surplus.", GOLD),
        ("2. ILLUSTRATIVE SCALE", "$10M/day cleared batch flow at\n15 bps excess surplus = $15k/day.\n15% take rate ≈ $820K ARR.", TEAL),
        ("3. DUAL TESTNET PROOF", "Bittensor NetUID 776 weights live\n+ Arbitrum Sepolia settleBatch ->\nShadow CoW Swap & Mainnet.", INK),
    ]
    cw = 520
    gap = 60
    for i, (head, body, col) in enumerate(pillars):
        x0 = 120 + i * (cw + gap)
        y0 = 325
        draw.rounded_rectangle([x0, y0, x0 + cw, y0 + 275], radius=10, fill=SURFACE, outline=BORDER, width=2)
        draw.rectangle([x0, y0, x0 + cw, y0 + 6], fill=col)
        draw.text((x0 + 34, y0 + 40), head, font=_load_font(25, bold=True, mono=True), fill=col)
        draw.multiline_text((x0 + 34, y0 + 102), body, font=_load_font(25), fill=INK, spacing=12)

    draw.rounded_rectangle([120, 665, 1800, 955], radius=10, fill=ELEV, outline=GOLD, width=2)
    draw.text((160, 702), "OPEN CLEARNET TODAY — DASHBOARD, SOURCE & ON-CHAIN RECEIPTS", font=_load_font(21, bold=True, mono=True), fill=GOLD)
    draw.text((160, 750), "Live App:   https://clearnet-subnet.vercel.app", font=_load_font(29, bold=True, mono=True), fill=TEAL)
    draw.text((160, 804), "GitHub:     https://github.com/koredeve/clearnet-subnet", font=_load_font(29, bold=True, mono=True), fill=INK)
    draw.text((160, 858), "Bittensor:  https://testnet.taostats.io/extrinsic/8735675-0007  (NetUID 776)", font=_load_font(24, bold=True, mono=True), fill=GOLD)
    draw.text(
        (160, 908),
        "Arbitrum Sepolia: 0xc6b85C7e163409D5148740896c32BBEa6D31B176  ·  tx 0x23098e1f...",
        font=_load_font(19, mono=True),
        fill=MUTED,
    )
    img.save(out)


def _synth_audio(
    text: str,
    stem: Path,
    out_wav: Path,
    prebuilt_audio: Path | None = None,
    edge_tts_bin: Path | None = None,
) -> float:
    if prebuilt_audio is not None and prebuilt_audio.exists() and prebuilt_audio.stat().st_size > 1024:
        raw_audio = prebuilt_audio
    elif edge_tts_bin is not None and edge_tts_bin.exists():
        raw_audio = stem.with_suffix(".mp3")
        try:
            subprocess.run(
                [
                    str(edge_tts_bin),
                    "--voice", "en-US-AndrewNeural",
                    "--rate=+3%",
                    "--text", text,
                    "--write-media", str(raw_audio),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except subprocess.CalledProcessError:
            raw_audio = stem.with_suffix(".aiff")
            subprocess.run(["say", "-v", "Daniel", "-r", "180", "-o", str(raw_audio), text], check=True)
    else:
        raw_audio = stem.with_suffix(".aiff")
        subprocess.run(["say", "-v", "Daniel", "-r", "180", "-o", str(raw_audio), text], check=True)

    subprocess.run(
        [
            "ffmpeg", "-y", "-i", str(raw_audio),
            "-af", "apad=pad_dur=0.55,loudnorm=I=-14:TP=-1.5:LRA=11",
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


def _render_single_segment(img_path: Path, wav_path: Path, dur: float, out_seg: Path) -> None:
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-loop", "1", "-framerate", "30", "-t", f"{dur:.3f}", "-i", str(img_path),
            "-i", str(wav_path),
            "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
            "-shortest",
            str(out_seg),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _render_live_sequence_segment(
    frame_paths: list[Path],
    wav_path: Path,
    dur: float,
    out_seg: Path,
) -> None:
    """Animate 3 live gateway rounds smoothly within exactly `dur` seconds."""
    n = len(frame_paths)
    sub_fade = 0.35
    per_slide = (dur + (n - 1) * sub_fade) / n

    cmd: list[str] = ["ffmpeg", "-y"]
    for p in frame_paths:
        cmd.extend(["-loop", "1", "-framerate", "30", "-t", f"{per_slide:.4f}", "-i", str(p)])
    cmd.extend(["-i", str(wav_path)])

    filters: list[str] = []
    prev = "[0:v]"
    cumulative = per_slide
    for i in range(1, n):
        offset = cumulative - sub_fade
        lbl = f"[sv{i}]" if i < n - 1 else "[vout]"
        filters.append(f"{prev}[{i}:v]xfade=transition=fade:duration={sub_fade:.3f}:offset={offset:.4f}{lbl}")
        cumulative = offset + per_slide
        prev = lbl

    cmd.extend([
        "-filter_complex", ";".join(filters),
        "-map", "[vout]",
        "-map", f"{n}:a",
        "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
        "-t", f"{dur:.3f}",
        str(out_seg),
    ])
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _concat_with_xfades(seg_mp4s: list[Path], durations: list[float], out_mp4: Path) -> None:
    if len(seg_mp4s) == 1:
        out_mp4.write_bytes(seg_mp4s[0].read_bytes())
        return

    cmd: list[str] = ["ffmpeg", "-y"]
    for p in seg_mp4s:
        cmd.extend(["-i", str(p)])

    filter_parts: list[str] = []
    n = len(seg_mp4s)

    prev_v = "[0:v]"
    cumulative = durations[0]
    for i in range(1, n):
        offset = cumulative - FADE_SEC
        out_v = f"[v{i}]" if i < n - 1 else "[v_xf]"
        filter_parts.append(
            f"{prev_v}[{i}:v]xfade=transition=fade:duration={FADE_SEC:.3f}:offset={offset:.3f}{out_v}"
        )
        cumulative = offset + durations[i]
        prev_v = out_v

    total_dur = cumulative
    fade_out_start = max(0.5, total_dur - 0.6)
    filter_parts.append(f"[v_xf]fade=t=in:st=0:d=0.40,fade=t=out:st={fade_out_start:.3f}:d=0.60,format=yuv420p[vout]")

    prev_a = "[0:a]"
    for i in range(1, n):
        out_a = f"[a{i}]" if i < n - 1 else "[a_xf]"
        filter_parts.append(f"{prev_a}[{i}:a]acrossfade=d={FADE_SEC:.3f}:c1=tri:c2=tri{out_a}")
        prev_a = out_a
    filter_parts.append(f"[a_xf]afade=t=in:st=0:d=0.25,afade=t=out:st={fade_out_start:.3f}:d=0.60[aout]")

    cmd.extend([
        "-filter_complex", ";".join(filter_parts),
        "-map", "[vout]",
        "-map", "[aout]",
        "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
        "-movflags", "+faststart",
        str(out_mp4),
    ])
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _resolve_edge_tts(explicit: str) -> Path | None:
    candidate = explicit.strip() or DEFAULT_EDGE_TTS
    if candidate:
        p = Path(candidate).expanduser()
        return p if p.exists() else None
    found = shutil.which("edge-tts")
    return Path(found) if found else None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--work-dir",
        default=str(DEFAULT_WORK_DIR),
        help="Scratch dir containing shot_live_r1/r2/r3.png + shot_live_board.png (default: .demo_work or CLEARNET_DEMO_WORK_DIR)",
    )
    parser.add_argument(
        "--voice-dir",
        default="",
        help="Dir with prebuilt ElevenLabs KELIGHT clips el_voice_01.mp3..el_voice_06.mp3 (default: <work-dir>)",
    )
    parser.add_argument(
        "--edge-tts",
        default="",
        help="Optional edge-tts binary for fallback narration when a prebuilt clip is missing",
    )
    parser.add_argument(
        "--require-prebuilt-voice",
        action="store_true",
        help="Fail instead of silently falling back to local TTS when a prebuilt voice clip is missing",
    )
    parser.add_argument("--output", default=str(OUT_REPO))
    parser.add_argument("--downloads-copy", default="", help="Optional extra path to copy the rendered MP4 to")
    args = parser.parse_args()

    work_dir = Path(args.work_dir).expanduser()
    voice_dir = Path(args.voice_dir).expanduser() if args.voice_dir else work_dir
    edge_tts_bin = _resolve_edge_tts(args.edge_tts)
    os.environ.setdefault("CLEARNET_DEMO_WORK_DIR", str(work_dir))
    work_dir.mkdir(parents=True, exist_ok=True)

    live_shots = [work_dir / "shot_live_r1.png", work_dir / "shot_live_r2.png", work_dir / "shot_live_r3.png"]
    live_board = work_dir / "shot_live_board.png"
    for p in [*live_shots, live_board]:
        if not p.exists():
            raise SystemExit(
                f"Missing live dashboard screenshot: {p}\n"
                "Capture the gateway/dashboard screenshots into --work-dir first (see docs/DEMO_SCRIPT.md)."
            )

    live_frames: list[Path] = []
    for idx, src in enumerate(live_shots, start=1):
        dst = work_dir / f"v4_frame_02_r{idx}.png"
        make_frame_from_screenshot(
            src,
            dst,
            "LIVE CLEARING FLOOR",
            "Live FastAPI Gateway · 9 sr25519 Miners Competing",
            GOLD,
            crop_box=(0, 0, 1920, 932),
            corner_pill=f"LIVE GATEWAY · ROUND {20 + idx}",
        )
        live_frames.append(dst)

    scenes = [
        (
            "v4_frame_01_intro.png",
            lambda p: make_frame_01_intro(p),
            "Hey everyone — if you've ever tried to swap real size across Uniswap V2, V3, and Curve, you know the deal. You either eat heavy slippage, or you rely on a closed solver cartel. So I built ClearNet: an open batch-auction clearing subnet on Bittensor, already live on testnet subnet 776.",
        ),
        (
            live_frames,
            None,
            "Let's jump straight into the live Clearing Floor. Every time a batch comes in, nine miners race to find the best route. First, they match opposing trades peer-to-peer in those gold Coincidence-of-Wants rings—zero AMM fees. Whatever's left gets split across V2, V3, and Curve pools in teal. You can watch rounds twenty-one through twenty-three clearing live right here, pushing CoW volume past a hundred and fourteen thousand dollars and beating the greedy baseline every single round.",
        ),
        (
            "v4_frame_03_redteam.png",
            lambda p: make_frame_from_screenshot(
                live_board,
                p,
                "ANTI-GAMING & SYBIL CAP",
                "Real-Time Red-Team Slashing & Cluster-Level WTA Cap",
                CRIMSON,
                crop_box=(0, 610, 1920, 1745),
                corner_pill="LIVE GATEWAY · ROUND 23",
            ),
            "Now, what stops miners from cheating? Everything is verified with deterministic math—no LLM judges at all. Scroll down to the leaderboard and you'll see our conservation cheater, double-spend attacker, and tampered-reveal miner all slashed straight to zero. And when four Sybil clones submit the same strategy, our cluster winner-take-all cap rewards just one winner and zeroes out every duplicate.",
        ),
        (
            "v4_frame_04_testnet.png",
            lambda p: make_frame_04_testnet(p),
            "This isn't just a local demo either. Here's the live terminal check against Bittensor testnet subnet 776. Both miners registered their axons, ran a real HTTP commit-reveal round, and our SetWeights transaction is confirmed applied on-chain with zero pending commits. Plus, two independent validators converge on the exact same weights while blocking unauthenticated callers.",
        ),
        (
            "v4_frame_05_settlement.png",
            lambda p: make_frame_05_settlement(p),
            "And we didn't stop at off-chain scoring. We deployed our attested ClearNet Settlement contract and concrete Uniswap V3 adapter live on Arbitrum Sepolia, and executed a real signed batch swap on-chain—verified end to end with EIP-712 signatures, replay protection, and over a hundred passing Python and Foundry tests in CI.",
        ),
        (
            "v4_frame_06_gtm.png",
            lambda p: make_frame_06_gtm(p),
            "The business model stays simple and aligned: wallets and aggregators only share a small slice of the extra surplus we generate above baseline—never on losses. Try the live dashboard, inspect our on-chain proofs, or check out the repo on GitHub. Thanks for watching!",
        ),
    ]

    seg_mp4s: list[Path] = []
    durations: list[float] = []
    for idx, (target, renderer, script_text) in enumerate(scenes, start=1):
        stem = work_dir / f"v4_voice_{idx:02d}"
        wav_path = work_dir / f"v4_voice_{idx:02d}.wav"
        el_mp3 = voice_dir / f"el_voice_{idx:02d}.mp3"
        has_prebuilt = el_mp3.exists() and el_mp3.stat().st_size > 1024
        if not has_prebuilt:
            if args.require_prebuilt_voice:
                raise SystemExit(f"Missing prebuilt voice clip: {el_mp3}")
            print(
                f"[voice] scene {idx}: prebuilt clip not found at {el_mp3}; using local fallback TTS "
                "(this will NOT reproduce the cloned ElevenLabs KELIGHT voice)."
            )
        dur = _synth_audio(
            script_text,
            stem,
            wav_path,
            prebuilt_audio=el_mp3 if has_prebuilt else None,
            edge_tts_bin=edge_tts_bin,
        )
        seg_path = work_dir / f"v4_seg_{idx:02d}.mp4"
        if isinstance(target, list):
            _render_live_sequence_segment(target, wav_path, dur, seg_path)
        else:
            assert renderer is not None
            img_path = work_dir / target
            renderer(img_path)
            _render_single_segment(img_path, wav_path, dur, seg_path)
        seg_mp4s.append(seg_path)
        durations.append(dur)
        print(f"Rendered {seg_path.name} ({dur:.2f}s)")

    out_repo = Path(args.output).expanduser()
    out_repo.parent.mkdir(parents=True, exist_ok=True)
    _concat_with_xfades(seg_mp4s, durations, out_repo)
    size_mb = out_repo.stat().st_size / (1024 * 1024)
    print(f"Saved {out_repo} ({size_mb:.2f} MB)")
    if args.downloads_copy:
        dst = Path(args.downloads_copy).expanduser()
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(out_repo.read_bytes())
        print(f"Copied to {dst}")


if __name__ == "__main__":
    main()
