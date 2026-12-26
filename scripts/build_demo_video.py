"""Build ClearNet's 1920x1080 30fps narrated Version 2 demo/pitch MP4."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys

from PIL import Image, ImageDraw, ImageFont

REPO = Path(__file__).resolve().parent.parent
SCRATCH = Path("/Users/mac/.gemini/antigravity/brain/8de0b9b8-4057-4d84-aa53-bcecab6cd9d2/scratch")
EDGE_TTS_BIN = Path("/Users/mac/Documents/Projects/portfolio/youtube-automation-engine/.venv/bin/edge-tts")
OUT_REPO = REPO / "data" / "clearnet-demo-v2.mp4"
OUT_DOWNLOADS = Path.home() / "Downloads" / "clearnet-demo-v2.mp4"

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

    cards = [
        ("LIVE TESTNET NETUID 776", "Active · 3 neurons · Applied\nSetWeights (8735675-0007)", GOLD),
        ("100% VERIFIED MATH", "Exact integer conservation, DFS\nacyclicity & sequential AMM replay", TEAL),
        ("EVM SETTLEMENT READY", "EIP-712 signed intents +\nClearNetSettlement.sol (16/16 pass)", CRIMSON),
    ]
    cw = 520
    gap = 55
    for idx, (head, body, col) in enumerate(cards):
        x0 = 120 + idx * (cw + gap)
        y0 = 700
        draw.rounded_rectangle([x0, y0, x0 + cw, y0 + 210], radius=8, fill=SURFACE, outline=BORDER, width=2)
        draw.rectangle([x0, y0, x0 + cw, y0 + 6], fill=col)
        draw.text((x0 + 34, y0 + 38), head, font=_load_font(26, bold=True, mono=True), fill=col)
        draw.multiline_text((x0 + 34, y0 + 96), body, font=_load_font(24), fill=INK, spacing=10)

    draw.text(
        (124, 975),
        "Bittensor SDK v11.3.17  ·  74 Pytest + 16 Foundry Passing  ·  clearnet-subnet.vercel.app",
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
    canvas.save(out)


def make_frame_04_testnet(out: Path) -> None:
    img = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(img)
    _draw_ribbon(draw, "TESTNET & BENCHMARK", "20-Round Tournament, Applied NetUID 776 Proof & Consensus", TEAL)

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
        "* UIDs 1,6,7,8 cluster k=4: one cluster-WTA winner per round; aggregate EMA = 0.4775.",
        font=_load_font(19, mono=True),
        fill=GOLD,
    )
    draw.text(
        (106, 895),
        "Subtensor u16 weights: [23194, 34245, 1320, 6776]  sum = 65,535 (1.000000)",
        font=_load_font(19, mono=True),
        fill=TEAL,
    )

    # Right top panel: Applied NetUID 776 Proof
    draw.rounded_rectangle([1250, 125, 1850, 560], radius=10, fill=SURFACE, outline=GOLD, width=2)
    draw.text((1286, 158), "BITTENSOR v11 · NETUID 776 APPLIED", font=_load_font(22, bold=True, mono=True), fill=GOLD)
    net_lines = [
        ("RegisterSubnet: Blk 8,733,479 (8733479-6)", INK),
        ("Active Block: 8,733,481 · 3 Neurons", TEAL),
        ("ServeAxon: UID 1 (8735407-0006)", INK),
        ("ServeAxon: UID 2 (8735410-0006)", INK),
        ("Live HTTP sn776_blk8735670 · Base $20,707", INK),
        ("SetWeights: 8735675-0007 (Blk 8,735,674)", GOLD),
        ("APPLIED @ Blk 8,735,958 · pending=[]", TEAL),
        ("Live weights: UID 1=0.5154 · UID 2=0.4846", TEAL),
        ("verify_live_testnet --require-applied -> 0", MUTED),
    ]
    ny = 214
    for txt, col in net_lines:
        draw.text((1286, ny), txt, font=_load_font(18, mono=True), fill=col)
        ny += 36

    # Right bottom panel: Dual-Validator Consensus & Auth
    draw.rounded_rectangle([1250, 595, 1850, 995], radius=10, fill=SURFACE, outline=TEAL, width=2)
    draw.text((1286, 628), "DUAL-VALIDATOR CONSENSUS & AUTH", font=_load_font(22, bold=True, mono=True), fill=TEAL)
    dual_lines = [
        ("2 independent sr25519 validators:", INK),
        ("problem_hash = 6806e46f... (identical)", TEAL),
        ("baseline = $18,362.93 (bit-exact match)", INK),
        ("u16 weights = [35197, 30338] (identical)", TEAL),
        ("--require-validator-auth allowlist", GOLD),
        ("Isolated auth_round_cache partition", INK),
        ("Unauthorized /v1/commit -> HTTP 403", CRIMSON),
        ("SSRF private/metadata IP block active", MUTED),
    ]
    dy = 684
    for txt, col in dual_lines:
        draw.text((1286, dy), txt, font=_load_font(18, mono=True), fill=col)
        dy += 36

    img.save(out)


def make_frame_05_settlement(out: Path) -> None:
    img = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(img)
    _draw_ribbon(draw, "EVM SETTLEMENT", "EIP-712 Signed Intents, Replay Guard & ClearNetSettlement.sol", GOLD)

    # Left panel: EIP-712 + Consumer Gateway
    draw.rounded_rectangle([70, 125, 935, 995], radius=10, fill=SURFACE, outline=BORDER, width=2)
    draw.rectangle([70, 125, 935, 131], fill=GOLD)
    draw.text((110, 162), "EIP-712 INTENTS & CONSUMER GATEWAY", font=_load_font(23, bold=True, mono=True), fill=GOLD)
    left_blocks = [
        ("TYPED STRUCTURAL SIGNATURE (clearnet/settlement/eip712.py)", GOLD, [
            "SwapIntent(signer, tokenIn, tokenOut, amountIn,",
            "  minAmountOut, nonce, deadline, allowPartial)",
            "Verified directly inside verify_plan() on filled intents",
        ]),
        ("GATEWAY SECURITY & REPLAY PROTECTION", TEAL, [
            "POST /v1/solve: X-API-Key auth + NonceReplayGuard (409 replay)",
            "POST /v1/settlement/encode -> attester-signed settleBatch(...)",
            "resolve_token_address() + canonical DEFAULT_VERIFIER_CONTRACT",
        ]),
        ("PRODUCTION NETWORK HARDENING", INK, [
            "TTL-protected LRU commit cache + asyncio.to_thread execution",
            "Per-IP rate limiting + persisted EMA state across restarts",
            "Metagraph SSRF filter blocks loopback / private / CGNAT / 169.254",
        ]),
    ]
    ly = 230
    for heading, hcol, bullets in left_blocks:
        draw.text((110, ly), heading, font=_load_font(18, bold=True, mono=True), fill=hcol)
        ly += 38
        for b in bullets:
            draw.text((126, ly), f"· {b}", font=_load_font(19, mono=True), fill=INK)
            ly += 38
        ly += 44

    # Right panel: ClearNetSettlement.sol + Foundry + CI
    draw.rounded_rectangle([985, 125, 1850, 995], radius=10, fill=SURFACE, outline=BORDER, width=2)
    draw.rectangle([985, 125, 1850, 131], fill=TEAL)
    draw.text((1025, 162), "ClearNetSettlement.sol · FOUNDRY & CI", font=_load_font(23, bold=True, mono=True), fill=TEAL)
    right_blocks = [
        ("ATOMIC ESCROW CONTRACT (Solidity 0.8.24)", TEAL, [
            "EIP-712 DOMAIN_SEPARATOR, INTENT_TYPEHASH & settlementDigest",
            "Attester-authorized batch + per-signer usedNonces[signer][nonce]",
            "Low-s ECDSA, deadline, slippage, reentrancy & self-funded guard",
            "Robust ERC-20 calls (standard + no-return) + atomic CoW solvency",
        ]),
        ("CROSS-LANGUAGE FOUNDRY & PYTEST SUITE", GOLD, [
            "cd contracts && forge test -vvv -> 16/16 PASSED (0 failed)",
            "Exact Python <-> Solidity digest & attestation parity",
            "pytest -v -> 74/74 PASSED (math, red-team, audit, settlement)",
            "GitHub Actions CI configured: pytest + Foundry + Vite",
        ]),
    ]
    ry = 230
    for heading, hcol, bullets in right_blocks:
        draw.text((1025, ry), heading, font=_load_font(18, bold=True, mono=True), fill=hcol)
        ry += 38
        for b in bullets:
            draw.text((1041, ry), f"· {b}", font=_load_font(19, mono=True), fill=INK)
            ry += 40
        ry += 48

    draw.rounded_rectangle([1025, 760, 1810, 945], radius=8, fill=ELEV, outline=TEAL, width=2)
    draw.text((1055, 792), "VERIFIED AUTOMATED CHECKS", font=_load_font(19, bold=True, mono=True), fill=TEAL)
    draw.text((1055, 838), "74/74 Pytest  ·  16/16 Foundry  ·  Vite Build OK", font=_load_font(23, bold=True, mono=True), fill=INK)
    draw.text((1055, 886), "Verified locally: pytest + Foundry + Vite  ·  CI runs on main", font=_load_font(19, mono=True), fill=GOLD)

    img.save(out)


def make_frame_06_gtm(out: Path) -> None:
    img = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(img)
    _draw_ribbon(draw, "GO-TO-MARKET", "Solver-as-a-Subnet Revenue Beyond Emissions", GOLD)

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
        ("3. APPLIED -> MAINNET", "Testnet NetUID 776 weights live ->\nShadow CoW Swap auctions ->\nMainnet + dTAO buybacks.", INK),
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
    draw.text((160, 702), "VERIFIED REPOSITORY, LIVE DASHBOARD & ON-CHAIN TESTNET PROOF", font=_load_font(21, bold=True, mono=True), fill=GOLD)
    draw.text((160, 750), "GitHub:     https://github.com/koredeve/clearnet-subnet", font=_load_font(30, bold=True, mono=True), fill=INK)
    draw.text((160, 804), "Dashboard:  https://clearnet-subnet.vercel.app", font=_load_font(30, bold=True, mono=True), fill=TEAL)
    draw.text((160, 858), "Testnet:    https://testnet.taostats.io/extrinsic/8735675-0007  (NetUID 776)", font=_load_font(26, bold=True, mono=True), fill=GOLD)
    draw.text(
        (160, 910),
        "README.md  ·  contracts/src/ClearNetSettlement.sol  ·  docs/INCENTIVE_MECHANISM.md",
        font=_load_font(19, mono=True),
        fill=MUTED,
    )
    img.save(out)


def _synth_audio(text: str, stem: Path, out_wav: Path) -> float:
    raw_audio = stem.with_suffix(".mp3")
    if EDGE_TTS_BIN.exists():
        try:
            subprocess.run(
                [
                    str(EDGE_TTS_BIN),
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
            "-af", "apad=pad_dur=0.65,loudnorm=I=-14:TP=-1.5:LRA=11",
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


def _concat_with_xfades(seg_mp4s: list[Path], durations: list[float], out_mp4: Path) -> None:
    if len(seg_mp4s) == 1:
        out_mp4.write_bytes(seg_mp4s[0].read_bytes())
        return

    cmd: list[str] = ["ffmpeg", "-y"]
    for p in seg_mp4s:
        cmd.extend(["-i", str(p)])

    filter_parts: list[str] = []
    n = len(seg_mp4s)

    # Video xfade chain (shortens timeline by FADE_SEC at each boundary)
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

    # Matching audio acrossfade chain (exact same FADE_SEC overlap per boundary)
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


def main() -> None:
    shot_hero = SCRATCH / "shot_hero_v2.png"
    shot_full = SCRATCH / "shot_full_v2.png"
    if not shot_hero.exists() or not shot_full.exists():
        raise SystemExit(f"Missing v2 dashboard screenshots in {SCRATCH}")

    slides = [
        (
            "frame_01_intro.png",
            lambda p: make_frame_01_intro(p),
            "Every on-chain swap across fragmented Uniswap V2, concentrated V3 ticks, and Curve pools loses value to slippage and closed solver cartels. ClearNet turns optimal batch-auction clearing into an open, deterministically verified Bittensor subnet—already live on Testnet NetUID 776 with applied on-chain weights and an atomic EVM settlement layer.",
        ),
        (
            "frame_02_topology.png",
            lambda p: make_frame_from_screenshot(
                shot_hero,
                p,
                "LIVE CLEARING FLOOR",
                "CoW Ring Netting + V2 / V3 / Curve Split Routing",
                GOLD,
                crop_box=(0, 0, 1920, 932),
            ),
            "Here is the live ClearNet Clearing Floor dashboard hosted on Vercel. Gold arcs highlight zero-fee Coincidence-of-Wants netting across opposing trades and three-way directed rings. Teal chords split remaining whale volume across Uniswap V2, multi-tick V3 bands, and Curve StableSwap pools.",
        ),
        (
            "frame_03_redteam.png",
            lambda p: make_frame_from_screenshot(
                shot_full,
                p,
                "ANTI-GAMING & SYBIL CAP",
                "sr25519 Commit-Reveal, Slashing & Cluster WTA Cap",
                CRIMSON,
                crop_box=(0, 610, 1920, 1745),
            ),
            "Every miner signs commit and reveal payloads with a Bittensor sr25519 hotkey. Conservation cheaters, double-spend pool attackers, and single-wei reveal tampers are slashed to zero weight. Sybil clones are caught by broad equivalence clustering and bounded by a cluster-level winner-take-all cap: exactly one best member of each cluster scores, exact copies and distinct near-equivalent routing variants receive zero, and aggregate cluster weight never beats one best solver.",
        ),
        (
            "frame_04_testnet.png",
            lambda p: make_frame_04_testnet(p),
            "Across twenty live-price benchmark rounds, CoW hybrid captured over eighty-three thousand dollars in average CoW volume and earned 0.5225 weight, while all attackers scored zero and the four-UID split cluster used one cluster-WTA slot per round and ended at 0.4775 aggregate EMA. On Bittensor Testnet NetUID 776, miners UID 1 and UID 2 registered ServeAxon endpoints, completed a real HTTP commit-reveal round, and submitted SetWeights extrinsic 8735675-0007—confirmed applied on-chain at block 8,735,958 with weights 0.5154 and 0.4846. Independent validators converge bit-for-bit on the same problem hash and u16 weights while rejecting unauthenticated commits.",
        ),
        (
            "frame_05_settlement.png",
            lambda p: make_frame_05_settlement(p),
            "ClearNet also ships consumer and settlement rails. Intents can be signed with EIP-712, checked directly inside verify plan, guarded by persisted replay protection, and encoded into ClearNetSettlement dot sol calldata only when the validator attester signs the exact round, intents, fills, and AMM swaps. Settlement is self-funded, supports standard and no-return ERC-20 tokens, and passes all sixteen Foundry Solidity tests—including cross-language digest and attestation parity—and all seventy-four pytest tests, with GitHub Actions running the same checks on push.",
        ),
        (
            "frame_06_gtm.png",
            lambda p: make_frame_06_gtm(p),
            "Commercially, wallets and DEX aggregators hit our solve and settlement endpoints and share ten to twenty percent of positive excess surplus above baseline—aligning emissions with real orderflow revenue. Inspect the code, live dashboard, and NetUID 776 on-chain receipts today.",
        ),
    ]

    seg_mp4s: list[Path] = []
    durations: list[float] = []
    for idx, (fname, renderer, script_text) in enumerate(slides, start=1):
        img_path = SCRATCH / fname
        renderer(img_path)
        stem = SCRATCH / f"v2_voice_{idx:02d}"
        wav_path = SCRATCH / f"v2_voice_{idx:02d}.wav"
        dur = _synth_audio(script_text, stem, wav_path)
        seg_path = SCRATCH / f"v2_seg_{idx:02d}.mp4"
        subprocess.run(
            [
                "ffmpeg", "-y",
                "-loop", "1", "-framerate", "30", "-t", f"{dur:.3f}", "-i", str(img_path),
                "-i", str(wav_path),
                "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
                "-shortest",
                str(seg_path),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        seg_mp4s.append(seg_path)
        durations.append(dur)
        print(f"Rendered {seg_path.name} ({dur:.2f}s)")

    OUT_REPO.parent.mkdir(parents=True, exist_ok=True)
    _concat_with_xfades(seg_mp4s, durations, OUT_REPO)
    OUT_DOWNLOADS.write_bytes(OUT_REPO.read_bytes())
    size_mb = OUT_REPO.stat().st_size / (1024 * 1024)
    print(f"Saved {OUT_REPO} ({size_mb:.2f} MB) and copy in {OUT_DOWNLOADS}")


if __name__ == "__main__":
    main()
