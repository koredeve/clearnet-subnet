"""Record ClearNet's live-action 1920x1080 30fps click-through demo video with cursor + ElevenLabs audio."""

from __future__ import annotations

import argparse
import asyncio
import base64
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
from typing import Any
import urllib.request

import websockets

REPO = Path(__file__).resolve().parent.parent
DEFAULT_WORK = Path("/Users/mac/.gemini/antigravity/brain/8de0b9b8-4057-4d84-aa53-bcecab6cd9d2/scratch")
OUT_REPO = REPO / "data" / "clearnet-demo-v5.mp4"
OUT_DOWNLOADS = Path.home() / "Downloads" / "clearnet-demo-v5.mp4"
CHROME_BIN = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")

W, H = 1920, 1080
FADE_SEC = 0.45

CURSOR_BOOTSTRAP_JS = r"""
(() => {
  if (window.__clearnetRecorderInit) return;
  window.__clearnetRecorderInit = true;

  function ensureOverlay() {
    if (!document.body) return null;
    let cur = document.getElementById("__cn_cursor");
    if (!cur) {
      cur = document.createElement("div");
      cur.id = "__cn_cursor";
      cur.style.cssText = [
        "position:fixed",
        "left:960px",
        "top:540px",
        "width:30px",
        "height:30px",
        "pointer-events:none",
        "z-index:2147483647",
        "transform:translate(-3px,-3px)",
        "filter:drop-shadow(0 3px 6px rgba(0,0,0,0.65))",
      ].join(";");
      cur.innerHTML = `<svg width="28" height="28" viewBox="0 0 28 28" fill="none" xmlns="http://www.w3.org/2000/svg">
        <path d="M4 3L22 14.5L13.5 16.5L9.5 24.5L4 3Z" fill="#FFFFFF" stroke="#0D1117" stroke-width="2.2" stroke-linejoin="round"/>
      </svg>`;
      document.body.appendChild(cur);
    }
    return cur;
  }

  window.__cnMoveCursor = (x, y) => {
    const cur = ensureOverlay();
    if (cur) {
      cur.style.left = x.toFixed(1) + "px";
      cur.style.top = y.toFixed(1) + "px";
    }
    const el = document.elementFromPoint(x, y);
    if (window.__cnLastHover && window.__cnLastHover !== el) {
      window.__cnLastHover.style.outline = window.__cnPrevOutline || "";
      window.__cnLastHover = null;
    }
    if (el && (el.closest("button, a, .kpi-card, .defense-item, tr"))) {
      const target = el.closest("button, a, .kpi-card, .defense-item, tr");
      if (window.__cnLastHover !== target) {
        window.__cnPrevOutline = target.style.outline || "";
        target.style.outline = "1.5px solid rgba(229, 169, 59, 0.55)";
        window.__cnLastHover = target;
      }
    }
  };

  window.__cnRipple = (x, y) => {
    ensureOverlay();
    const ring = document.createElement("div");
    ring.style.cssText = [
      "position:fixed",
      `left:${x}px`,
      `top:${y}px`,
      "width:16px",
      "height:16px",
      "border-radius:999px",
      "border:3px solid #E5A93B",
      "background:rgba(229,169,59,0.28)",
      "pointer-events:none",
      "z-index:2147483646",
      "transform:translate(-50%,-50%) scale(1)",
      "opacity:1",
      "transition:transform 420ms cubic-bezier(0.22,1,0.36,1), opacity 420ms ease-out",
    ].join(";");
    document.body.appendChild(ring);
    requestAnimationFrame(() => {
      ring.style.transform = "translate(-50%,-50%) scale(3.4)";
      ring.style.opacity = "0";
    });
    setTimeout(() => ring.remove(), 500);
  };

  window.__cnCenterOf = (sel) => {
    const el = document.querySelector(sel);
    if (!el) return null;
    const r = el.getBoundingClientRect();
    return { x: r.left + r.width / 2, y: r.top + r.height / 2, w: r.width, h: r.height };
  };

  window.__cnClickSelector = (sel) => {
    const el = document.querySelector(sel);
    if (!el) return null;
    const r = el.getBoundingClientRect();
    const x = r.left + r.width / 2;
    const y = r.top + r.height / 2;
    window.__cnMoveCursor(x, y);
    window.__cnRipple(x, y);
    el.click();
    return { x, y };
  };

  window.__cnInjectClosingBar = () => {
    if (document.getElementById("__cn_closing_bar")) return;
    const bar = document.createElement("div");
    bar.id = "__cn_closing_bar";
    bar.style.cssText = [
      "position:fixed",
      "left:48px",
      "right:48px",
      "bottom:22px",
      "padding:14px 24px",
      "background:rgba(20,27,36,0.94)",
      "border:1.5px solid #E5A93B",
      "border-radius:10px",
      "display:flex",
      "justify-content:space-between",
      "align-items:center",
      "font-family:Menlo,SFMono-Regular,monospace",
      "font-size:15px",
      "color:#ECE8DF",
      "box-shadow:0 12px 32px rgba(0,0,0,0.55)",
      "z-index:2147483640",
    ].join(";");
    bar.innerHTML = `
      <span style="color:#E5A93B;font-weight:700;">CLEARNET · TRACK 1 LIVE PROOF</span>
      <span style="color:#38B2AC;">clearnet-subnet.vercel.app</span>
      <span>github.com/koredeve/clearnet-subnet</span>
      <span style="color:#E5A93B;">NetUID 776 · Arb Sepolia 0xc6b85C7e...</span>
    `;
    document.body.appendChild(bar);
  };

  if (document.readyState !== "loading") ensureOverlay();
  else window.addEventListener("DOMContentLoaded", ensureOverlay);
})();
"""


def _build_terminal_html(
    testnet_txt: str,
    dual_txt: str,
    arb_txt: str,
    forge_txt: str,
    pytest_txt: str,
) -> str:
    payload = {
        "testnet": testnet_txt.strip(),
        "dual": dual_txt.strip(),
        "arb": arb_txt.strip(),
        "tests": (forge_txt.strip() + "\n\n" + pytest_txt.strip()).strip(),
    }
    payload_json = json.dumps(payload)
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>ClearNet Terminal Verification</title>
<style>
  * {{ box-sizing: border-box; }}
  html, body {{
    margin: 0;
    width: 1920px;
    height: 1080px;
    background: #0D1117;
    color: #ECE8DF;
    font-family: Menlo, SFMono-Regular, Consolas, monospace;
    overflow: hidden;
  }}
  .desktop {{
    width: 100%;
    height: 100%;
    padding: 44px 72px;
    background:
      radial-gradient(circle at 18% 12%, rgba(56,178,172,0.10), transparent 40%),
      radial-gradient(circle at 82% 88%, rgba(229,169,59,0.09), transparent 42%),
      #0D1117;
    display: flex;
    flex-direction: column;
    gap: 18px;
  }}
  .header-strip {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 12px 20px;
    background: #141B24;
    border: 1px solid #273242;
    border-radius: 10px;
    font-size: 16px;
  }}
  .header-tag {{ color: #E5A93B; font-weight: 700; letter-spacing: 0.04em; }}
  .header-sub {{ color: #93A0B0; }}
  .terminal {{
    flex: 1;
    background: #0B0F15;
    border: 1.5px solid #273242;
    border-radius: 12px;
    box-shadow: 0 24px 60px rgba(0,0,0,0.6);
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }}
  .titlebar {{
    height: 44px;
    background: #141B24;
    border-bottom: 1px solid #273242;
    display: flex;
    align-items: center;
    padding: 0 18px;
    gap: 9px;
  }}
  .dot {{ width: 13px; height: 13px; border-radius: 50%; }}
  .dot.r {{ background: #E05A5A; }}
  .dot.y {{ background: #E5A93B; }}
  .dot.g {{ background: #38B2AC; }}
  .titletext {{
    margin-left: 14px;
    color: #93A0B0;
    font-size: 14px;
  }}
  .screen {{
    flex: 1;
    padding: 24px 30px;
    overflow-y: auto;
    font-size: 17px;
    line-height: 1.48;
    white-space: pre-wrap;
  }}
  .cmd-line {{ color: #ECE8DF; margin: 10px 0 6px; }}
  .prompt {{ color: #38B2AC; font-weight: 700; }}
  .cmd-text {{ color: #E5A93B; font-weight: 700; }}
  .out-block {{
    margin: 4px 0 18px;
    padding: 12px 16px;
    background: rgba(20, 27, 36, 0.72);
    border-left: 3px solid #38B2AC;
    border-radius: 6px;
    color: #D7E0EA;
    font-size: 15.5px;
  }}
  .out-block.gold {{ border-left-color: #E5A93B; }}
  .cursor-block {{
    display: inline-block;
    width: 10px;
    height: 19px;
    background: #E5A93B;
    vertical-align: middle;
    margin-left: 3px;
  }}
</style>
</head>
<body>
<div class="desktop">
  <div class="header-strip">
    <span class="header-tag">CLEARNET · LIVE ON-CHAIN &amp; TEST VERIFICATION TERMINAL</span>
    <span class="header-sub">Bittensor Testnet NetUID 776 · Arbitrum Sepolia (421614) · 101 Pytest + 21 Foundry</span>
  </div>
  <div class="terminal" id="term-box">
    <div class="titlebar">
      <span class="dot r"></span><span class="dot y"></span><span class="dot g"></span>
      <span class="titletext">mac@clearnet-subnet — zsh (1920×1080)</span>
    </div>
    <div class="screen" id="term-screen"><div class="cmd-line"><span class="prompt">clearnet-subnet %</span> <span class="cmd-text" id="active-cmd"></span><span class="cursor-block"></span></div></div>
  </div>
</div>
<script>
const OUTPUTS = {payload_json};
window.__termClear = () => {{
  const scr = document.getElementById("term-screen");
  scr.innerHTML = '<div class="cmd-line"><span class="prompt">clearnet-subnet %</span> <span class="cmd-text" id="active-cmd"></span><span class="cursor-block"></span></div>';
}};
window.__termSetActiveCmd = (txt) => {{
  const el = document.getElementById("active-cmd");
  if (el) el.textContent = txt;
}};
window.__termCommitBlock = (cmd, key, gold) => {{
  const scr = document.getElementById("term-screen");
  const curLine = scr.lastElementChild;
  if (curLine) curLine.remove();
  const cmdDiv = document.createElement("div");
  cmdDiv.className = "cmd-line";
  cmdDiv.innerHTML = '<span class="prompt">clearnet-subnet %</span> <span class="cmd-text"></span>';
  cmdDiv.querySelector(".cmd-text").textContent = cmd;
  scr.appendChild(cmdDiv);

  const outDiv = document.createElement("pre");
  outDiv.className = "out-block" + (gold ? " gold" : "");
  outDiv.textContent = OUTPUTS[key] || "";
  scr.appendChild(outDiv);

  const nextLine = document.createElement("div");
  nextLine.className = "cmd-line";
  nextLine.innerHTML = '<span class="prompt">clearnet-subnet %</span> <span class="cmd-text" id="active-cmd"></span><span class="cursor-block"></span>';
  scr.appendChild(nextLine);
  scr.scrollTop = scr.scrollHeight;
}};
</script>
</body>
</html>"""


class _CdpSession:
    def __init__(self, ws: Any) -> None:
        self.ws = ws
        self._id = 0

    async def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._id += 1
        req_id = self._id
        await self.ws.send(json.dumps({"id": req_id, "method": method, "params": params or {}}))
        while True:
            raw = await self.ws.recv()
            msg = json.loads(raw)
            if msg.get("id") == req_id:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method} error: {msg['error']}")
                return msg.get("result", {})

    async def eval_js(self, expr: str) -> Any:
        res = await self.call(
            "Runtime.evaluate",
            {"expression": expr, "returnByValue": True, "awaitPromise": True},
        )
        return res.get("result", {}).get("value")

    async def capture_frame(self, out_path: Path) -> None:
        res = await self.call("Page.captureScreenshot", {"format": "jpeg", "quality": 92})
        out_path.write_bytes(base64.b64decode(res["data"]))


class _RecordingSegment:
    def __init__(self, cdp: _CdpSession, frame_dir: Path, target_dur: float) -> None:
        self.cdp = cdp
        self.frame_dir = frame_dir
        self.frame_dir.mkdir(parents=True, exist_ok=True)
        self.target_dur = target_dur
        self.t0 = time.monotonic()
        self.frames: list[tuple[Path, float]] = []
        self.cx = 960.0
        self.cy = 540.0
        self.scroll_y = 0.0

    def elapsed(self) -> float:
        return time.monotonic() - self.t0

    async def snap(self) -> None:
        idx = len(self.frames)
        p = self.frame_dir / f"f_{idx:05d}.jpg"
        t = self.elapsed()
        await self.cdp.capture_frame(p)
        self.frames.append((p, t))

    async def move_cursor(self, tx: float, ty: float, dur: float = 0.9) -> None:
        sx, sy = self.cx, self.cy
        start = time.monotonic()
        while True:
            u = min(1.0, (time.monotonic() - start) / max(0.05, dur))
            # Cubic ease-in-out
            e = 4 * u * u * u if u < 0.5 else 1 - pow(-2 * u + 2, 3) / 2
            x = sx + (tx - sx) * e
            y = sy + (ty - sy) * e
            await self.cdp.eval_js(f"window.__cnMoveCursor && window.__cnMoveCursor({x:.2f}, {y:.2f})")
            await self.snap()
            if u >= 1.0 or self.elapsed() >= self.target_dur:
                break
        self.cx, self.cy = tx, ty

    async def move_to_selector(self, sel: str, dur: float = 0.9, dx: float = 0.0, dy: float = 0.0) -> tuple[float, float]:
        box = await self.cdp.eval_js(f"window.__cnCenterOf && window.__cnCenterOf({json.dumps(sel)})")
        if box:
            tx, ty = float(box["x"]) + dx, float(box["y"]) + dy
        else:
            tx, ty = self.cx, self.cy
        await self.move_cursor(tx, ty, dur=dur)
        return tx, ty

    async def click_selector(self, sel: str, move_dur: float = 0.85) -> None:
        await self.move_to_selector(sel, dur=move_dur)
        await self.hold(0.18)
        await self.cdp.eval_js(f"window.__cnClickSelector && window.__cnClickSelector({json.dumps(sel)})")
        await self.hold(0.45)

    async def smooth_scroll(self, target_y: float, dur: float = 2.0) -> None:
        sy = self.scroll_y
        start = time.monotonic()
        while True:
            u = min(1.0, (time.monotonic() - start) / max(0.05, dur))
            e = 4 * u * u * u if u < 0.5 else 1 - pow(-2 * u + 2, 3) / 2
            y = sy + (target_y - sy) * e
            await self.cdp.eval_js(f"window.scrollTo(0, {y:.1f})")
            await self.snap()
            if u >= 1.0 or self.elapsed() >= self.target_dur:
                break
        self.scroll_y = target_y

    async def type_command(self, cmd: str, out_key: str, gold: bool = False, type_dur: float = 2.2) -> None:
        start = time.monotonic()
        n = len(cmd)
        while True:
            u = min(1.0, (time.monotonic() - start) / max(0.2, type_dur))
            k = max(0, min(n, int(u * n)))
            await self.cdp.eval_js(f"window.__termSetActiveCmd({json.dumps(cmd[:k])})")
            await self.snap()
            if u >= 1.0 or self.elapsed() >= self.target_dur:
                break
        await self.hold(0.25)
        await self.cdp.eval_js(
            f"window.__termCommitBlock({json.dumps(cmd)}, {json.dumps(out_key)}, {'true' if gold else 'false'})"
        )
        await self.snap()

    async def hold(self, dur: float) -> None:
        end_t = min(self.target_dur, self.elapsed() + dur)
        while self.elapsed() < end_t:
            await self.snap()
            await asyncio.sleep(0.015)

    async def finish_to_target(self) -> None:
        while self.elapsed() < self.target_dur:
            await self.snap()
            await asyncio.sleep(0.015)

    def render_mp4(self, wav_path: Path, out_mp4: Path) -> None:
        if len(self.frames) < 2:
            raise RuntimeError(f"Too few captured frames in {self.frame_dir}")
        concat_file = self.frame_dir / "frames.txt"
        lines: list[str] = []
        for i in range(len(self.frames) - 1):
            p, t0 = self.frames[i]
            _, t1 = self.frames[i + 1]
            dt = max(0.02, t1 - t0)
            lines.append(f"file '{p}'")
            lines.append(f"duration {dt:.4f}")
        last_p, last_t = self.frames[-1]
        tail_dt = max(0.03, self.target_dur - last_t)
        lines.append(f"file '{last_p}'")
        lines.append(f"duration {tail_dt:.4f}")
        lines.append(f"file '{last_p}'")
        concat_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

        subprocess.run(
            [
                "ffmpeg", "-y",
                "-f", "concat", "-safe", "0", "-i", str(concat_file),
                "-i", str(wav_path),
                "-vf", "fps=30,scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2:color=#0D1117,format=yuv420p",
                "-c:v", "libx264", "-preset", "medium", "-crf", "19", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
                "-t", f"{self.target_dur:.4f}",
                str(out_mp4),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


def _ffprobe_duration(path: Path) -> float:
    out = subprocess.check_output(
        [
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(path),
        ],
        text=True,
    ).strip()
    return float(out)


def _concat_with_xfades(seg_mp4s: list[Path], durations: list[float], out_mp4: Path) -> None:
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
        "-c:v", "libx264", "-preset", "medium", "-crf", "19", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
        "-movflags", "+faststart",
        str(out_mp4),
    ])
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class _DualRootHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args: Any, dist_dir: str, term_html: Path, **kwargs: Any) -> None:
        self._term_html = term_html
        super().__init__(*args, directory=dist_dir, **kwargs)

    def do_GET(self) -> None:  # noqa: N802
        if self.path.split("?", 1)[0] == "/demo-terminal.html":
            data = self._term_html.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        super().do_GET()

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        pass


async def _record_all(work_dir: Path, voice_dir: Path) -> None:
    # Load normalized KELIGHT WAVs
    wavs = [voice_dir / f"el_v5_{i:02d}.wav" for i in range(1, 7)]
    for w in wavs:
        if not w.exists():
            raise SystemExit(f"Missing voiceover WAV: {w}")
    durs = [_ffprobe_duration(w) for w in wavs]
    print("Voiceover durations:", [round(d, 2) for d in durs])

    # Load real captured stdout files for live terminal scenes
    term_html = work_dir / "demo-terminal.html"
    term_html.write_text(
        _build_terminal_html(
            (work_dir / "live_term_testnet_read.txt").read_text(encoding="utf-8"),
            (work_dir / "live_term_dual.txt").read_text(encoding="utf-8"),
            (work_dir / "live_term_arb.txt").read_text(encoding="utf-8"),
            (work_dir / "live_term_forge.txt").read_text(encoding="utf-8"),
            (work_dir / "live_term_pytest.txt").read_text(encoding="utf-8"),
        ),
        encoding="utf-8",
    )

    frames_root = work_dir / "v5_frames"
    if frames_root.exists():
        shutil.rmtree(frames_root)
    frames_root.mkdir(parents=True)

    chrome_profile = work_dir / "chrome_cdp_profile"
    if chrome_profile.exists():
        shutil.rmtree(chrome_profile)

    gw_proc = subprocess.Popen(
        [
            str(REPO / ".venv" / "bin" / "uvicorn"),
            "clearnet.network.gateway:create_gateway_app",
            "--factory", "--host", "127.0.0.1", "--port", "8080",
        ],
        cwd=str(REPO),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    handler = partial(_DualRootHandler, dist_dir=str(REPO / "dashboard" / "dist"), term_html=term_html)
    httpd = ThreadingHTTPServer(("127.0.0.1", 4173), handler)
    srv_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    srv_thread.start()

    chrome_proc = subprocess.Popen(
        [
            str(CHROME_BIN),
            "--headless=new",
            "--remote-debugging-port=9222",
            f"--user-data-dir={chrome_profile}",
            "--window-size=1920,1080",
            "--force-device-scale-factor=1",
            "--hide-scrollbars",
            "--disable-gpu",
            "--no-first-run",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    try:
        # Wait for gateway + Chrome CDP
        for _ in range(40):
            try:
                urllib.request.urlopen("http://127.0.0.1:8080/v1/testnet-status", timeout=1)
                break
            except Exception:
                await asyncio.sleep(0.25)

        ws_url = None
        for _ in range(40):
            try:
                targets = json.loads(urllib.request.urlopen("http://127.0.0.1:9222/json", timeout=1).read())
                pages = [t for t in targets if t.get("type") == "page"]
                if pages:
                    ws_url = pages[0]["webSocketDebuggerUrl"]
                    break
            except Exception:
                await asyncio.sleep(0.25)
        if not ws_url:
            raise RuntimeError("Could not connect to Chrome CDP on 127.0.0.1:9222")

        async with websockets.connect(ws_url, max_size=50 * 1024 * 1024) as ws:
            cdp = _CdpSession(ws)
            await cdp.call("Page.enable")
            await cdp.call("Runtime.enable")
            await cdp.call(
                "Emulation.setDeviceMetricsOverride",
                {"width": W, "height": H, "deviceScaleFactor": 1, "mobile": False},
            )
            await cdp.call("Page.addScriptToEvaluateOnNewDocument", {"source": CURSOR_BOOTSTRAP_JS})

            async def nav_and_wait(url: str) -> None:
                await cdp.call("Page.navigate", {"url": url})
                for _ in range(40):
                    ready = await cdp.eval_js("document.readyState === 'complete' && !!document.body")
                    if ready:
                        break
                    await asyncio.sleep(0.15)
                await asyncio.sleep(0.6)
                await cdp.eval_js(CURSOR_BOOTSTRAP_JS)

            seg_mp4s: list[Path] = []

            # Scene 1: Live Clearing Floor Hero (wait for KPI strip & SVG loaded)
            await nav_and_wait("http://127.0.0.1:4173")
            for _ in range(30):
                loaded = await cdp.eval_js("!!document.querySelector('.kpi-card')")
                if loaded:
                    break
                await asyncio.sleep(0.15)
            await asyncio.sleep(0.4)

            s1 = _RecordingSegment(cdp, frames_root / "seg1", durs[0])
            await s1.hold(2.0)
            await s1.move_to_selector(".brand-title", dur=1.2)
            await s1.hold(1.5)
            await s1.move_to_selector("a.status-pill.live", dur=1.3)
            await s1.hold(2.5)
            await s1.move_to_selector(".kpi-card.gold", dur=1.2)
            await s1.hold(2.0)
            await s1.move_to_selector(".kpi-card.teal", dur=1.0)
            await s1.hold(2.0)
            await s1.move_to_selector("svg", dur=1.4)
            await s1.finish_to_target()
            seg1_mp4 = work_dir / "v5_seg_01.mp4"
            s1.render_mp4(wavs[0], seg1_mp4)
            seg_mp4s.append(seg1_mp4)
            print("Rendered seg 1")

            # Scene 2: Real Click-Through — click Run Live Clearing Round TWICE
            s2 = _RecordingSegment(cdp, frames_root / "seg2", durs[1])
            s2.cx, s2.cy = s1.cx, s1.cy
            await s2.hold(1.4)
            await s2.click_selector("button.primary-btn", move_dur=1.1)
            # Wait cleanly while round runs live, hovering CoW ring as it updates
            await s2.move_to_selector("svg", dur=1.5)
            await s2.hold(5.5)
            await s2.move_to_selector(".cow-list", dur=1.4, dy=-40)
            await s2.hold(4.5)
            await s2.move_to_selector(".chart-wrap", dur=1.4)
            await s2.hold(2.5)
            # Click Run Live Clearing Round a second time
            await s2.click_selector("button.primary-btn", move_dur=1.1)
            await s2.move_to_selector(".kpi-card.gold", dur=1.4)
            await s2.hold(3.0)
            await s2.move_to_selector("svg", dur=1.4)
            await s2.finish_to_target()
            seg2_mp4 = work_dir / "v5_seg_02.mp4"
            s2.render_mp4(wavs[1], seg2_mp4)
            seg_mp4s.append(seg2_mp4)
            print("Rendered seg 2")

            # Scene 3: Smooth scroll down to Red-Team Feed & Leaderboard
            s3 = _RecordingSegment(cdp, frames_root / "seg3", durs[2])
            s3.cx, s3.cy = s2.cx, s2.cy
            await s3.hold(0.8)
            await s3.smooth_scroll(690, dur=2.2)
            await s3.hold(2.5)
            await s3.move_to_selector(".defense-item.slashed", dur=1.3)
            await s3.hold(4.5)
            await s3.move_to_selector(".defense-item.sybil", dur=1.2)
            await s3.hold(4.5)
            await s3.move_to_selector("tbody tr:nth-child(1)", dur=1.4)
            await s3.hold(3.0)
            await s3.move_to_selector("tbody tr:nth-child(2)", dur=1.2)
            await s3.hold(3.5)
            await s3.move_to_selector("tbody tr:nth-child(6)", dur=1.2)
            await s3.finish_to_target()
            seg3_mp4 = work_dir / "v5_seg_03.mp4"
            s3.render_mp4(wavs[2], seg3_mp4)
            seg_mp4s.append(seg3_mp4)
            print("Rendered seg 3")

            # Scene 4: Live Terminal — Testnet NetUID 776 & Dual-Validator Check
            await nav_and_wait("http://127.0.0.1:4173/demo-terminal.html")
            s4 = _RecordingSegment(cdp, frames_root / "seg4", durs[3])
            await s4.move_cursor(480, 260, dur=0.7)
            await s4.cdp.eval_js("window.__cnRipple(480, 260)")
            await s4.hold(0.3)
            await s4.type_command(".venv/bin/python scripts/verify_live_testnet.py", "testnet", gold=False, type_dur=2.3)
            await s4.hold(8.2)
            await s4.type_command(".venv/bin/python scripts/verify_dual_validator_consensus.py", "dual", gold=True, type_dur=2.3)
            await s4.finish_to_target()
            seg4_mp4 = work_dir / "v5_seg_04.mp4"
            s4.render_mp4(wavs[3], seg4_mp4)
            seg_mp4s.append(seg4_mp4)
            print("Rendered seg 4")

            # Scene 5: Live Terminal — Arbitrum Sepolia Settlement & 101 Pytest + 21 Foundry
            s5 = _RecordingSegment(cdp, frames_root / "seg5", durs[4])
            s5.cx, s5.cy = 480, 320
            await s5.hold(0.5)
            await s5.type_command(
                ".venv/bin/python -B scripts/verify_arbitrum_settlement_proof.py --offline",
                "arb",
                gold=True,
                type_dur=2.5,
            )
            await s5.hold(8.0)
            await s5.type_command(
                "(cd contracts && forge test --summary) && pytest -q",
                "tests",
                gold=False,
                type_dur=2.2,
            )
            await s5.move_cursor(740, 620, dur=1.4)
            await s5.finish_to_target()
            seg5_mp4 = work_dir / "v5_seg_05.mp4"
            s5.render_mp4(wavs[4], seg5_mp4)
            seg_mp4s.append(seg5_mp4)
            print("Rendered seg 5")

            # Scene 6: Back to Live Dashboard Hero + Links Footer
            await nav_and_wait("http://127.0.0.1:4173")
            for _ in range(30):
                loaded = await cdp.eval_js("!!document.querySelector('.kpi-card')")
                if loaded:
                    break
                await asyncio.sleep(0.15)
            await cdp.eval_js("window.__cnInjectClosingBar && window.__cnInjectClosingBar()")
            await asyncio.sleep(0.3)

            s6 = _RecordingSegment(cdp, frames_root / "seg6", durs[5])
            await s6.hold(1.5)
            await s6.move_to_selector("#__cn_closing_bar", dur=1.6, dx=-260)
            await s6.hold(3.5)
            await s6.move_to_selector("#__cn_closing_bar", dur=1.8, dx=220)
            await s6.hold(3.0)
            await s6.move_to_selector("a.status-pill.live", dur=1.5)
            await s6.finish_to_target()
            seg6_mp4 = work_dir / "v5_seg_06.mp4"
            s6.render_mp4(wavs[5], seg6_mp4)
            seg_mp4s.append(seg6_mp4)
            print("Rendered seg 6")

            OUT_REPO.parent.mkdir(parents=True, exist_ok=True)
            _concat_with_xfades(seg_mp4s, durs, OUT_REPO)
            OUT_DOWNLOADS.write_bytes(OUT_REPO.read_bytes())
            size_mb = OUT_REPO.stat().st_size / (1024 * 1024)
            print(f"Saved {OUT_REPO} ({size_mb:.2f} MB) and copy in {OUT_DOWNLOADS}")

    finally:
        for p in (chrome_proc, gw_proc):
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    p.kill()
        httpd.shutdown()
        httpd.server_close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Record ClearNet v5 live click-through demo MP4.")
    parser.add_argument("--work-dir", type=Path, default=DEFAULT_WORK)
    parser.add_argument("--voice-dir", type=Path, default=DEFAULT_WORK)
    args = parser.parse_args()
    asyncio.run(_record_all(args.work_dir, args.voice_dir))


if __name__ == "__main__":
    main()
