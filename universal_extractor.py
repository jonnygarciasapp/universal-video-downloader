#!/usr/bin/env python3
"""Universal video extractor and downloader: yt-dlp native + headless browser CDP sniffer."""

from __future__ import annotations

import html as htmllib
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import websocket

import video_downloader as core


STREAM_EXTS = (".m3u8", ".mpd", ".mp4", ".webm", ".mkv", ".mov")
SUB_EXTS = (".vtt", ".srt", ".ass", ".ssa")
IGNORE_URL_HINTS = (
    "doubleclick.",
    "googlesyndication.",
    "googletagmanager.",
    "google-analytics.",
    "statlytic.",
    "rtmark.",
    "llvpn.",
    "luugy.",
    "kaspersky-labs.",
    "jwpltx.",
    "/ping.gif",
    "favicon.",
    "thumb",
    "sprite",
    "preview",
)
DOM_MEDIA_RE = re.compile(
    r'https?://[^\s"\'<>\\]+?(?:videoplayback\?[^\s"\'<>\\]+|\.(?:m3u8|mp4|mpd|webm)(?:\?[^\s"\'<>\\]*)?)',
    re.I,
)
DOM_SUB_RE = re.compile(
    r'https?://[^\s"\'<>\\]+?\.(?:vtt|srt|ass)(?:\?[^\s"\'<>\\]*)?',
    re.I,
)


@dataclass
class CapturedStream:
    url: str
    headers: dict[str, str] = field(default_factory=dict)
    content_type: str = ""
    content_length: int = 0
    score: int = 0


@dataclass
class SniffResult:
    title: str
    streams: list[CapturedStream]
    subtitles: list[tuple[str, dict[str, str]]]
    iframe_urls: list[str] = field(default_factory=list)
    cookies: dict[str, str] = field(default_factory=dict)
    user_agent: str = core.USER_AGENT


def find_browser_binary() -> str:
    candidates = [
        shutil.which("msedge"),
        shutil.which("chrome"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for c in candidates:
        if c and Path(c).is_file():
            return str(c)
    raise RuntimeError(
        "Microsoft Edge ou Google Chrome nao encontrado para captura universal."
    )


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _header_get(headers: dict[str, str], name: str) -> str:
    low = name.lower()
    for k, v in headers.items():
        if k.lower() == low:
            return str(v)
    return ""


SEGMENT_RE = re.compile(r"(?:^|/)(?:seg|segment|frag|chunk|part)[-_]?\d+|\.(?:ts|m4s|aac)(?:\?|$)", re.I)


def _score_stream(url: str, content_type: str, content_length: int, quality: str = "best") -> int:
    ul = url.lower()
    path = urllib.parse.urlparse(ul).path
    ctl = content_type.lower()
    if any(h in ul for h in IGNORE_URL_HINTS):
        return -100
    if ul.startswith(("blob:", "data:")):
        return -100
    if "video/mp2t" in ctl or SEGMENT_RE.search(path):
        return -100

    score = 0
    if path.endswith(".m3u8") or ".m3u8" in ul or "mpegurl" in ctl:
        score += 120
        if any(k in path for k in ("master", "playlist", "index")):
            score += 30
        if "audio" in ul and "video" not in ul:
            score -= 30
    elif path.endswith(".mpd") or ".mpd" in ul or "dash+xml" in ctl:
        score += 110
    elif "videoplayback" in ul:
        if "itag=" not in ul or "mime=audio" in ul:
            return -50
        itag_m = re.search(r"[?&]itag=(\d+)", ul)
        itag = int(itag_m.group(1)) if itag_m else 0
        q = quality.lower().strip()
        prefer_low = q in ("360", "480")
        if itag in (37, 22):
            score += 75 if prefer_low else 125
        elif itag == 18:
            score += 110 if prefer_low else 85
        else:
            score += 70
    elif path.endswith((".mp4", ".webm", ".mkv", ".mov")) or any(
        k in ctl for k in ("video/mp4", "video/webm", "video/x-matroska", "video/quicktime")
    ):
        score += 75
        if content_length and content_length < 300_000:
            score -= 80
        elif content_length >= 5_000_000:
            score += 40
    return score


def _unescape_html_urls(raw_html: str) -> str:
    return (
        htmllib.unescape(raw_html)
        .replace("\\u0026", "&")
        .replace("\\u003d", "=")
        .replace("\\u002F", "/")
        .replace("\\u002f", "/")
        .replace("\\/", "/")
    )


def sniff_page_streams(
    page_url: str,
    timeout_sec: float = 18.0,
    quality: str = "best",
    ctx: core.DownloadContext | None = None,
) -> SniffResult:
    ctx = ctx or core.DownloadContext()
    ctx.check_cancelled()
    browser_bin = find_browser_binary()
    port = _free_port()
    prof_dir = tempfile.mkdtemp(prefix="univ_cdp_")

    proc = subprocess.Popen(
        [
            browser_bin,
            f"--remote-debugging-port={port}",
            "--remote-allow-origins=*",
            f"--user-data-dir={prof_dir}",
            "--headless=new",
            "--mute-audio",
            "--disable-gpu",
            "--window-size=1280,720",
            "--autoplay-policy=no-user-gesture-required",
            "--no-first-run",
            "--no-default-browser-check",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        **core.no_window_kwargs(),
    )
    ctx.active_procs.append(proc)

    req_map: dict[str, CapturedStream] = {}
    subs_map: dict[str, dict[str, str]] = {}
    iframe_urls: list[str] = []
    cookies_by_domain: dict[str, str] = {}
    page_title = ""
    captured_ua = core.USER_AGENT
    ws: websocket.WebSocket | None = None

    try:
        page_ws_url = None
        for _ in range(50):
            ctx.check_cancelled()
            try:
                raw = urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=1).read()
                pages = json.loads(raw)
                page_target = next((p for p in pages if p.get("type") == "page"), None)
                if page_target and "webSocketDebuggerUrl" in page_target:
                    page_ws_url = page_target["webSocketDebuggerUrl"]
                    break
            except Exception:
                time.sleep(0.15)

        if not page_ws_url:
            raise RuntimeError("Nao foi possivel iniciar o navegador para capturar o stream.")

        ws = websocket.create_connection(page_ws_url, timeout=0.5)
        msg_id = 0
        session_ids: list[str | None] = [None]
        session_urls: dict[str | None, str] = {None: page_url}
        pending_cmds: dict[int, tuple[str, str | None]] = {}

        def send(method: str, params: dict[str, Any] | None = None, session_id: str | None = None) -> int:
            nonlocal msg_id
            msg_id += 1
            payload: dict[str, Any] = {"id": msg_id, "method": method, "params": params or {}}
            if session_id:
                payload["sessionId"] = session_id
            assert ws is not None
            ws.send(json.dumps(payload))
            return msg_id

        send("Page.enable")
        send("Network.enable")
        send("Runtime.enable")
        send("Target.setAutoAttach", {"autoAttach": True, "waitForDebuggerOnStart": False, "flatten": True})
        send("Page.navigate", {"url": page_url})

        start = time.time()
        deadline = start + timeout_sec
        clicked_play = False
        last_dom_scan = 0.0
        title_cmd_id = -1
        cookies_cmd_id = -1
        got_master_at: float | None = None

        while time.time() < deadline:
            ctx.check_cancelled()
            elapsed = time.time() - start

            if not clicked_play and elapsed >= 3.0 and not any(s.score >= 100 for s in req_map.values()):
                clicked_play = True
                rect_js = """(() => {
                    const els = Array.from(document.querySelectorAll(
                        '#player a[href], .player a[href], iframe, video, #player, .play-btn, .play-box-iframe, ' +
                        '.jw-display-icon-container, .plyr__control--overlaid, .vjs-big-play-button, button[aria-label*=Play]'
                    ));
                    const out = [];
                    for (const e of els) {
                        const r0 = e.getBoundingClientRect();
                        if (r0.width <= 40 && r0.height <= 40) continue;
                        try { e.scrollIntoView({block: 'center', behavior: 'instant'}); } catch (_) {}
                        const r = e.getBoundingClientRect();
                        out.push({
                            tag: e.tagName,
                            href: e.tagName === 'A' ? (e.href || '') : '',
                            x: r.left + r.width / 2,
                            y: r.top + r.height / 2,
                            w: r.width,
                            h: r.height
                        });
                    }
                    return JSON.stringify(out);
                })()"""
                cid = send("Runtime.evaluate", {"expression": rect_js})
                pending_cmds[cid] = ("rects", None)

            if elapsed >= 3.2 and (elapsed - last_dom_scan) >= 2.5:
                last_dom_scan = elapsed
                dom_js = """(() => {
                    const vids = Array.from(document.querySelectorAll('video, source'))
                        .map(v => v.currentSrc || v.src || '')
                        .filter(Boolean);
                    const iframes = Array.from(document.querySelectorAll('iframe'))
                        .map(f => f.src || '')
                        .filter(u => /^https?:\\/\\//i.test(u));
                    return JSON.stringify({
                        href: window.location.href || '',
                        vids: vids,
                        iframes: iframes,
                        html: document.documentElement ? document.documentElement.innerHTML : ''
                    });
                })()"""
                for sid in list(session_ids):
                    try:
                        cid = send("Runtime.evaluate", {"expression": dom_js}, session_id=sid)
                        pending_cmds[cid] = ("dom", sid)
                    except Exception:
                        pass

            if title_cmd_id < 0 and elapsed >= 2.5:
                title_cmd_id = send("Runtime.evaluate", {"expression": "document.title"})

            # Early exit once a strong stream (master m3u8 or high-score videoplayback) is captured
            best_score = max((s.score for s in req_map.values()), default=0)
            if best_score >= 115 and got_master_at is None:
                got_master_at = time.time()
            if got_master_at is not None and (time.time() - got_master_at) >= 2.2 and last_dom_scan > 0:
                break

            try:
                raw_ev = ws.recv()
            except websocket.WebSocketTimeoutException:
                continue
            except Exception:
                break

            ev = json.loads(raw_ev)
            ev_id = ev.get("id")
            if ev_id == title_cmd_id:
                val = (ev.get("result") or {}).get("result", {}).get("value")
                if isinstance(val, str) and val.strip():
                    page_title = val.strip()
                continue

            if ev_id == cookies_cmd_id:
                for ck in ((ev.get("result") or {}).get("cookies") or []):
                    dom = str(ck.get("domain") or "").lstrip(".")
                    name = str(ck.get("name") or "")
                    val = str(ck.get("value") or "")
                    if dom and name:
                        prev = cookies_by_domain.get(dom, "")
                        cookies_by_domain[dom] = f"{prev}; {name}={val}" if prev else f"{name}={val}"
                continue

            if ev_id in pending_cmds:
                kind, sid = pending_cmds.pop(ev_id)
                val = (ev.get("result") or {}).get("result", {}).get("value")
                if kind == "rects" and isinstance(val, str):
                    try:
                        items = json.loads(val)
                        # If there is a protector link inside #player (e.g. anitube.biz), navigate/click it directly first
                        nav_href = next((it.get("href") for it in items if it.get("href")), "")
                        if nav_href and nav_href != page_url and not any(h in nav_href.lower() for h in IGNORE_URL_HINTS):
                            send("Page.navigate", {"url": nav_href})
                        else:
                            for item in items:
                                if item["w"] > 80 and item["h"] > 80 and item["x"] > 0 and item["y"] > 0:
                                    x, y = item["x"], item["y"]
                                    send("Input.dispatchMouseEvent", {"type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1})
                                    send("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": x, "y": y, "button": "left", "clickCount": 1})
                    except Exception:
                        pass
                elif kind == "dom" and isinstance(val, str):
                    try:
                        data = json.loads(val)
                        ref = data.get("href") or session_urls.get(sid) or page_url
                        for iu in data.get("iframes") or []:
                            if not any(h in iu.lower() for h in IGNORE_URL_HINTS) and iu not in iframe_urls:
                                iframe_urls.append(iu)
                        for vu in data.get("vids") or []:
                            sc = _score_stream(vu, "video/mp4", 0, quality)
                            if sc > 0 and vu not in req_map:
                                req_map[vu] = CapturedStream(url=vu, headers={"Referer": ref}, content_type="video/mp4", score=sc + 10)
                        unesc = _unescape_html_urls(data.get("html") or "")
                        for mu in DOM_MEDIA_RE.findall(unesc):
                            sc = _score_stream(mu, "", 0, quality)
                            if sc > 0:
                                existing = req_map.get(mu)
                                if not existing or sc > existing.score:
                                    req_map[mu] = CapturedStream(url=mu, headers={"Referer": ref}, score=sc)
                        for su in DOM_SUB_RE.findall(unesc):
                            if not any(h in su.lower() for h in IGNORE_URL_HINTS):
                                subs_map.setdefault(su, {"Referer": ref})
                    except Exception:
                        pass
                continue

            method = ev.get("method")
            params = ev.get("params") or {}

            if method == "Target.attachedToTarget":
                sid = params.get("sessionId")
                t_url = (params.get("targetInfo") or {}).get("url") or page_url
                if sid:
                    session_ids.append(sid)
                    session_urls[sid] = str(t_url)
                    send("Network.enable", session_id=sid)
                    send("Runtime.enable", session_id=sid)

            elif method == "Network.requestWillBeSent":
                req = params.get("request") or {}
                u = str(req.get("url") or "")
                ul = u.lower()
                hdrs = {str(k): str(v) for k, v in (req.get("headers") or {}).items()}
                ua = _header_get(hdrs, "User-Agent")
                if ua:
                    captured_ua = ua
                if any(h in ul for h in IGNORE_URL_HINTS) or ul.startswith(("blob:", "data:")):
                    continue

                if any(ext in ul for ext in SUB_EXTS) or "/subtitles/" in ul:
                    subs_map.setdefault(u, hdrs)
                    continue

                if any(ext in ul for ext in STREAM_EXTS) or "master" in ul or "playlist" in ul or "videoplayback" in ul:
                    sc = _score_stream(u, "", 0, quality)
                    if sc > 0:
                        existing = req_map.get(u)
                        if not existing or sc > existing.score:
                            req_map[u] = CapturedStream(url=u, headers=hdrs, score=sc)

            elif method == "Network.responseReceived":
                resp = params.get("response") or {}
                u = str(resp.get("url") or "")
                ul = u.lower()
                if any(h in ul for h in IGNORE_URL_HINTS) or ul.startswith(("blob:", "data:")):
                    continue
                resp_hdrs = resp.get("headers") or {}
                ct = _header_get(resp_hdrs, "content-type")
                cl_str = _header_get(resp_hdrs, "content-length")
                cl = int(cl_str) if cl_str.isdigit() else 0
                ctl = ct.lower()

                if "text/vtt" in ctl or any(ext in ul for ext in SUB_EXTS):
                    subs_map.setdefault(u, req_map[u].headers if u in req_map else {"Referer": page_url})
                    continue

                if any(k in ctl for k in ("mpegurl", "dash+xml", "video/mp4", "video/webm", "video/x-matroska")) or any(
                    ext in ul for ext in STREAM_EXTS
                ):
                    sc = _score_stream(u, ct, cl, quality)
                    if sc > 0:
                        prev_hdrs = req_map[u].headers if u in req_map else {"Referer": page_url}
                        req_map[u] = CapturedStream(
                            url=u,
                            headers=prev_hdrs,
                            content_type=ct,
                            content_length=cl,
                            score=sc,
                        )
                    elif u in req_map and sc <= 0:
                        del req_map[u]

        # Grab cookies for captured streams
        try:
            cookies_cmd_id = send("Network.getAllCookies")
            c_deadline = time.time() + 1.5
            while time.time() < c_deadline:
                ev = json.loads(ws.recv())
                if ev.get("id") == cookies_cmd_id:
                    for ck in ((ev.get("result") or {}).get("cookies") or []):
                        dom = str(ck.get("domain") or "").lstrip(".")
                        name = str(ck.get("name") or "")
                        val = str(ck.get("value") or "")
                        if dom and name:
                            prev = cookies_by_domain.get(dom, "")
                            cookies_by_domain[dom] = f"{prev}; {name}={val}" if prev else f"{name}={val}"
                    break
        except Exception:
            pass

        if not page_title and ws is not None:
            try:
                tid = send("Runtime.evaluate", {"expression": "document.title"})
                for _ in range(10):
                    ev = json.loads(ws.recv())
                    if ev.get("id") == tid:
                        val = (ev.get("result") or {}).get("result", {}).get("value")
                        if isinstance(val, str):
                            page_title = val.strip()
                        break
            except Exception:
                pass
    finally:
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass
        if proc in ctx.active_procs:
            ctx.active_procs.remove(proc)
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                **core.no_window_kwargs(),
            )
        else:
            proc.terminate()
        shutil.rmtree(prof_dir, ignore_errors=True)

    streams = sorted(req_map.values(), key=lambda s: s.score, reverse=True)
    subtitles = list(subs_map.items())
    return SniffResult(
        title=page_title or "video",
        streams=streams,
        subtitles=subtitles,
        iframe_urls=iframe_urls,
        cookies=cookies_by_domain,
        user_agent=captured_ua,
    )


def _cookies_for_url(url: str, cookies_by_domain: dict[str, str]) -> str:
    host = urllib.parse.urlparse(url).netloc.lower().split(":")[0]
    parts = [v for dom, v in cookies_by_domain.items() if host == dom or host.endswith("." + dom)]
    return "; ".join(p for p in parts if p)


def probe_yt_dlp(url: str) -> dict[str, Any] | None:
    """Return yt-dlp JSON info if natively supported (or generic found media), else None."""
    yt_dlp_bin = core.resolve_tool("yt-dlp")
    cmd = [
        yt_dlp_bin,
        "--no-playlist",
        "--dump-single-json",
        "--no-warnings",
        url,
    ]
    res = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=25,
        **core.no_window_kwargs(),
    )
    if res.returncode != 0 or not res.stdout.strip():
        return None
    try:
        info = json.loads(res.stdout)
    except json.JSONDecodeError:
        return None
    extractor = str(info.get("extractor_key") or info.get("extractor") or "")
    formats = info.get("formats") or []
    if extractor.lower() == "generic":
        ext = str(info.get("ext") or "").lower()
        if (not formats and not info.get("url")) or ext in ("html", "htm", "php", ""):
            return None
    return info


def _yt_dlp_format_selector(quality: str) -> str:
    q = quality.lower().strip()
    if q in ("best", "max", "highest", ""):
        return "bv*[ext=mp4]+ba[ext=m4a]/bv*+ba/b[ext=mp4]/b"
    height = int(re.sub(r"\D", "", q) or 1080)
    return (
        f"bv*[height<={height}][ext=mp4]+ba[ext=m4a]/"
        f"bv*[height<={height}]+ba/"
        f"b[height<={height}]/bv*+ba/b"
    )


def download_via_yt_dlp_native(
    url: str,
    out_dir: Path,
    quality: str,
    sub_spec: str,
    embed_subs: bool,
    fragments: int,
    overwrite: bool,
    max_size_mb: float | None,
    ctx: core.DownloadContext,
    title_hint: str | None = None,
    compress_pct: float | None = None,
) -> Path:
    yt_dlp_bin = core.resolve_tool("yt-dlp")
    out_dir.mkdir(parents=True, exist_ok=True)

    info = probe_yt_dlp(url)
    title = core.sanitize_filename((info or {}).get("title") or title_hint or "video")
    final_mp4 = out_dir / f"{title}.mp4"

    if final_mp4.exists() and not overwrite:
        if compress_pct:
            ctx.log(f"[compactando] Compactando arquivo existente ({final_mp4.name}) em -{compress_pct:.0f}%...")
            core.compress_video(final_mp4, compress_pct=compress_pct, ctx=ctx)
            ctx.log(f"[concluido] {final_mp4}")
        elif max_size_mb and final_mp4.stat().st_size > int(max_size_mb * 1_000_000):
            ctx.log(f"[compactando] Arquivo existente ({final_mp4.name}) excede {max_size_mb:.0f} MB...")
            core.compress_video(final_mp4, max_mb=max_size_mb, ctx=ctx)
            ctx.log(f"[concluido] {final_mp4}")
        else:
            ctx.log(f"[pulando] Ja existe: {final_mp4}")
        return final_mp4

    fmt = _yt_dlp_format_selector(quality)
    cmd = [
        yt_dlp_bin,
        "--newline",
        "--no-playlist",
        "--no-part",
        "--http-chunk-size",
        "10M",
        "-N",
        str(fragments),
        "-f",
        fmt,
        "--merge-output-format",
        "mp4",
    ]
    if overwrite:
        cmd.append("--force-overwrites")

    spec = sub_spec.lower().strip()
    if spec not in ("none", "off", "false", "0", ""):
        langs = "all" if "all" in spec else ("pt.*,pt,por,en.*,en,eng" if any(k in spec for k in ("brazil", "por", "pt")) else spec)
        cmd += ["--write-subs", "--write-auto-subs", "--sub-langs", langs, "--sub-format", "vtt/srt/best"]
        if embed_subs:
            cmd.append("--embed-subs")

    out_tpl = str(out_dir / f"{title}.%(ext)s")
    cmd += ["-o", out_tpl, url]

    ctx.check_cancelled()
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        **core.no_window_kwargs(),
    )
    ctx.active_procs.append(proc)
    pct_re = re.compile(r"\[download\]\s+(\d+(?:\.\d+)?)%\s+of\s+~?\s*([^\s]+)(?:.*?at\s+([^\s]+))?(?:.*?ETA\s+([^\s]+))?")
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            ctx.check_cancelled()
            s = line.strip()
            if not s:
                continue
            m = pct_re.search(s)
            if m and ctx.on_progress:
                pct = float(m.group(1))
                size = m.group(2)
                speed = m.group(3) or ""
                eta = m.group(4) or ""
                detail = f"Baixando: {pct:.1f}% de {size}"
                if speed:
                    detail += f" ({speed}" + (f", ETA {eta}" if eta and eta != "Unknown" else "") + ")"
                ctx.on_progress(pct, detail)
            elif s.startswith("["):
                ctx.log(f"  {s}")
        ret = proc.wait()
        ctx.check_cancelled()
        if ret != 0:
            raise subprocess.CalledProcessError(ret, cmd)
    finally:
        if proc in ctx.active_procs:
            ctx.active_procs.remove(proc)

    if not final_mp4.exists():
        candidates = sorted(out_dir.glob(f"{title}.*"), key=lambda p: p.stat().st_mtime, reverse=True)
        media = next((p for p in candidates if p.suffix.lower() in (".mp4", ".mkv", ".webm")), None)
        if media:
            final_mp4 = media

    if (compress_pct or max_size_mb) and final_mp4.exists():
        core.compress_video(final_mp4, max_mb=max_size_mb, compress_pct=compress_pct, ctx=ctx)

    ctx.log(f"[concluido] {final_mp4}")
    return final_mp4


def _run_yt_dlp_with_headers(
    url: str,
    out_path: Path,
    referer: str,
    user_agent: str,
    cookie_header: str,
    fragments: int,
    ctx: core.DownloadContext,
    stage_label: str,
) -> None:
    yt_dlp_bin = core.resolve_tool("yt-dlp")
    cmd = [
        yt_dlp_bin,
        "--newline",
        "--no-part",
        "--http-chunk-size",
        "10M",
        "-N",
        str(fragments),
        "--referer",
        referer,
        "--user-agent",
        user_agent,
    ]
    if cookie_header:
        cmd += ["--add-header", f"Cookie: {cookie_header}"]
    cmd += ["-o", str(out_path), url]

    ctx.check_cancelled()
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        **core.no_window_kwargs(),
    )
    ctx.active_procs.append(proc)
    pct_re = re.compile(r"\[download\]\s+(\d+(?:\.\d+)?)%\s+of\s+~?\s*([^\s]+)(?:.*?at\s+([^\s]+))?(?:.*?ETA\s+([^\s]+))?")
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            ctx.check_cancelled()
            s = line.strip()
            if not s:
                continue
            m = pct_re.search(s)
            if m and ctx.on_progress:
                pct = float(m.group(1))
                size = m.group(2)
                speed = m.group(3) or ""
                eta = m.group(4) or ""
                detail = f"{stage_label}: {pct:.1f}% de {size}"
                if speed:
                    detail += f" ({speed}" + (f", ETA {eta}" if eta and eta != "Unknown" else "") + ")"
                ctx.on_progress(pct, detail)
            elif s.startswith("[") and not s.startswith("[download]"):
                ctx.log(f"  {s}")
        ret = proc.wait()
        ctx.check_cancelled()
        if ret != 0:
            raise subprocess.CalledProcessError(ret, cmd)
    finally:
        if proc in ctx.active_procs:
            ctx.active_procs.remove(proc)


def _download_captured_subtitles(
    subtitles: list[tuple[str, dict[str, str]]],
    sub_spec: str,
    out_stem: Path,
    embed_subs: bool,
    ctx: core.DownloadContext,
) -> list[tuple[str, Path]]:
    spec = sub_spec.lower().strip()
    if not subtitles or spec in ("none", "off", "false", "0", ""):
        return []
    wanted = [s.strip() for s in spec.split(",") if s.strip()]
    match_all = "all" in wanted
    saved: list[tuple[str, Path]] = []
    used: set[str] = set()

    for sub_url, hdrs in subtitles:
        fname = Path(urllib.parse.urlparse(sub_url).path).name
        if not (match_all or any(w in fname.lower() for w in wanted)):
            continue
        ext = Path(fname).suffix.lower()
        if ext not in SUB_EXTS:
            ext = ".vtt"
        tag = core.sanitize_filename(Path(fname).stem.lower())
        if tag in used:
            continue
        used.add(tag)
        sub_path = Path(f"{out_stem}.{tag}{ext}")
        ref = _header_get(hdrs, "Referer") or sub_url
        try:
            content = core.http_get(sub_url, headers={"Referer": ref})
            sub_path.write_text(content, encoding="utf-8")
            saved.append((tag, sub_path))
            if not embed_subs:
                ctx.log(f"  [legenda] {sub_path.name}")
        except Exception as exc:
            ctx.log(f"  [aviso] Falha ao baixar legenda {fname}: {exc}")
    return saved


def download_via_sniffer(
    page_url: str,
    out_dir: Path,
    quality: str,
    audio_pref: str | None,
    sub_spec: str,
    embed_subs: bool,
    fragments: int,
    overwrite: bool,
    max_size_mb: float | None,
    ctx: core.DownloadContext,
    compress_pct: float | None = None,
) -> Path:
    ctx.log("[navegador] Abrindo pagina para capturar stream de video...")
    if ctx.on_progress:
        ctx.on_progress(None, "Capturando stream no navegador...")
    sniff = sniff_page_streams(page_url, timeout_sec=18.0, quality=quality, ctx=ctx)
    if not sniff.streams:
        for iu in sniff.iframe_urls:
            if "blogger.com" in iu.lower():
                continue
            info = probe_yt_dlp(iu)
            if info:
                ctx.log(f"[motor] Iframe suportado via yt-dlp: {iu[:80]}")
                return download_via_yt_dlp_native(
                    url=iu,
                    out_dir=out_dir,
                    quality=quality,
                    sub_spec=sub_spec,
                    embed_subs=embed_subs,
                    fragments=fragments,
                    overwrite=overwrite,
                    max_size_mb=max_size_mb,
                    ctx=ctx,
                    title_hint=sniff.title,
                    compress_pct=compress_pct,
                )
        raise RuntimeError(
            "Nenhum stream de video encontrado nesta pagina. "
            "Se voce colou a pagina inicial ou lista de episodios, cole o link direto da pagina do video/episodio."
        )

    title = core.sanitize_filename(sniff.title)
    out_dir.mkdir(parents=True, exist_ok=True)
    final_mp4 = out_dir / f"{title}.mp4"

    if final_mp4.exists() and not overwrite:
        if compress_pct:
            ctx.log(f"[compactando] Compactando arquivo existente ({final_mp4.name}) em -{compress_pct:.0f}%...")
            core.compress_video(final_mp4, compress_pct=compress_pct, ctx=ctx)
            ctx.log(f"[concluido] {final_mp4}")
        elif max_size_mb and final_mp4.stat().st_size > int(max_size_mb * 1_000_000):
            ctx.log(f"[compactando] Arquivo existente ({final_mp4.name}) excede {max_size_mb:.0f} MB...")
            core.compress_video(final_mp4, max_mb=max_size_mb, ctx=ctx)
            ctx.log(f"[concluido] {final_mp4}")
        else:
            ctx.log(f"[pulando] Ja existe: {final_mp4}")
        return final_mp4

    last_err: Exception | None = None
    downloaded = False
    for idx, best in enumerate(sniff.streams, start=1):
        ctx.check_cancelled()
        ref = _header_get(best.headers, "Referer") or page_url
        cookie_hdr = _cookies_for_url(best.url, sniff.cookies)
        ctx.log(f"[capturado {idx}/{len(sniff.streams)}] {sniff.title} -> {best.url[:90]}...")
        is_m3u8 = ".m3u8" in best.url.lower() or "mpegurl" in best.content_type.lower()
        try:
            if is_m3u8:
                variants, audios, hls_subs = core.parse_master_m3u8(best.url, referer=ref)
                video_url = best.url
                if variants:
                    variant = core.pick_video_variant(variants, quality)
                    video_url = variant.url
                    ctx.log(f"  [video] {variant.name} ({variant.height}p)")
                audio = core.pick_audio_track(audios, audio_pref) if audios else None
                if audio:
                    ctx.log(f"  [audio] {audio.name} ({audio.language})")

                with tempfile.TemporaryDirectory() as tmpdir:
                    tmp = Path(tmpdir)
                    tmp_video = tmp / "video.mp4"
                    _run_yt_dlp_with_headers(
                        video_url, tmp_video, ref, sniff.user_agent, cookie_hdr, fragments, ctx, "Video"
                    )

                    tmp_audio: Path | None = None
                    if audio:
                        tmp_audio = tmp / "audio.m4a"
                        _run_yt_dlp_with_headers(
                            audio.url, tmp_audio, ref, sniff.user_agent, cookie_hdr, fragments, ctx, "Audio"
                        )

                    sub_files = _download_captured_subtitles(sniff.subtitles, sub_spec, out_dir / title, embed_subs, ctx)
                    if not sub_files and hls_subs:
                        sub_files = core.download_subtitles([], hls_subs, sub_spec, out_dir / title, embed_subs, ctx=ctx)

                    if tmp_audio or (embed_subs and sub_files):
                        ctx.log("  [ffmpeg] combinando video/audio...")
                        if ctx.on_progress:
                            ctx.on_progress(None, "Combinando video e audio...")
                        core.mux_media(tmp_video, tmp_audio, sub_files, final_mp4, embed_subs=embed_subs)
                        if embed_subs:
                            for _, sp in sub_files:
                                sp.unlink(missing_ok=True)
                    else:
                        shutil.move(str(tmp_video), str(final_mp4))
            else:
                with tempfile.TemporaryDirectory() as tmpdir:
                    tmp_video = Path(tmpdir) / "video.mp4"
                    _run_yt_dlp_with_headers(
                        best.url, tmp_video, ref, sniff.user_agent, cookie_hdr, fragments, ctx, "Video"
                    )
                    sub_files = _download_captured_subtitles(sniff.subtitles, sub_spec, out_dir / title, embed_subs, ctx)
                    if embed_subs and sub_files:
                        core.mux_media(tmp_video, None, sub_files, final_mp4, embed_subs=True)
                        for _, sp in sub_files:
                            sp.unlink(missing_ok=True)
                    else:
                        shutil.move(str(tmp_video), str(final_mp4))
            downloaded = True
            break
        except InterruptedError:
            raise
        except Exception as exc:
            last_err = exc
            ctx.log(f"  [aviso] Stream {idx} falhou ({exc}); tentando proximo...")

    if not downloaded:
        raise RuntimeError(f"Todos os streams capturados falharam. Ultimo erro: {last_err}")

    if (compress_pct or max_size_mb) and final_mp4.exists():
        core.compress_video(final_mp4, max_mb=max_size_mb, compress_pct=compress_pct, ctx=ctx)

    ctx.log(f"[concluido] {final_mp4}")
    return final_mp4


def is_aniwaves_url(url: str) -> bool:
    host = urllib.parse.urlparse(url).netloc.lower()
    return "aniwaves." in host or "aniwave." in host


def analyze_any_url(url: str, ctx: core.DownloadContext | None = None) -> dict[str, Any]:
    ctx = ctx or core.DownloadContext()
    if is_aniwaves_url(url):
        origin, anime_id, anime_title, url_ep_slug = core.parse_watch_page(url)
        episodes = core.fetch_episodes(origin, anime_id, referer=url)
        target_ep = next(
            (e for e in episodes if url_ep_slug and (e.slug == url_ep_slug or e.num == url_ep_slug)),
            episodes[0],
        )
        servers = core.fetch_servers(origin, target_ep, referer=url)
        sv_names = sorted({f"{s.name} ({s.media_type.upper()})" for s in servers})
        audios_found: list[str] = []
        typed = [s for s in servers if s.media_type == "sub"]
        for pref in core.SERVER_PRIORITY:
            match = next((s for s in typed if s.name.lower() == pref), None)
            if not match:
                continue
            try:
                _, gs = core.resolve_embed_sources(origin, match, referer=url)
                src = gs.get("sources")
                if isinstance(src, str):
                    variants, audios, _ = core.parse_master_m3u8(src, referer=core.VHSCDN_REFERER)
                    audios_found = [a.name for a in audios if a.name]
                    quals = ", ".join(f"{v.height}p" for v in variants if v.height)
                    ctx.log(f"[analise] {anime_title} | Ep {target_ep.num} | {match.name}: {quals}")
                break
            except Exception:
                continue
        return {
            "mode": "aniwaves",
            "summary": f"{anime_title} — {len(episodes)} ep(s) | Servidores: {', '.join(sv_names)}",
            "default_ep": target_ep.num if url_ep_slug else "",
            "audios": audios_found or ["Japanese", "Brazil", "English", "Spanish"],
        }

    info = probe_yt_dlp(url)
    if info:
        title = info.get("title") or "Video"
        ext_name = info.get("extractor_key") or info.get("extractor") or "yt-dlp"
        fmts = info.get("formats") or []
        heights = sorted({int(f["height"]) for f in fmts if f.get("height")})
        q_str = ", ".join(f"{h}p" for h in heights[-5:]) if heights else "padrao"
        est_bytes = 0
        for f in fmts:
            fs = f.get("filesize") or f.get("filesize_approx") or 0
            if fs > est_bytes:
                est_bytes = int(fs)
        if not est_bytes and info.get("duration"):
            max_tbr = max((float(f.get("tbr") or 0) for f in fmts), default=0.0)
            if max_tbr > 0:
                est_bytes = int(max_tbr * 1000 / 8 * float(info["duration"]))
        est_mb = round(est_bytes / 1_000_000, 1) if est_bytes > 0 else None
        ctx.log(f"[analise] {title} ({ext_name}) | Qualidades: {q_str}")
        return {
            "mode": "yt-dlp",
            "summary": f"{title} — Suportado via {ext_name} ({q_str})",
            "default_ep": "",
            "audios": ["padrao"],
            "est_size_mb": est_mb,
        }

    ctx.log("[analise] Site nao suportado diretamente pelo yt-dlp; testando captura via navegador...")
    sniff = sniff_page_streams(url, timeout_sec=18.0, ctx=ctx)
    if not sniff.streams:
        raise RuntimeError(
            "Nenhum stream de video encontrado nesta pagina. "
            "Se voce colou a pagina inicial ou lista de episodios, cole o link direto da pagina do video/episodio."
        )
    best = sniff.streams[0]
    est_mb = round(best.content_length / 1_000_000, 1) if best.content_length > 0 else None
    ctx.log(
        f"[analise] {sniff.title} | {len(sniff.streams)} stream(s) capturado(s) | "
        f"{len(sniff.subtitles)} legenda(s)"
    )
    return {
        "mode": "sniffer",
        "summary": f"{sniff.title} — Capturado via navegador ({len(sniff.streams)} stream, {len(sniff.subtitles)} legendas)",
        "default_ep": "",
        "audios": ["padrao"],
        "est_size_mb": est_mb,
    }


def download_any_url(
    url: str,
    out_dir: Path,
    quality: str = "best",
    audio_pref: str | None = None,
    sub_spec: str = "brazil",
    embed_subs: bool = False,
    fragments: int = 4,
    overwrite: bool = False,
    max_size_mb: float | None = None,
    ctx: core.DownloadContext | None = None,
    compress_pct: float | None = None,
) -> Path:
    ctx = ctx or core.DownloadContext()
    ctx.log(f"[info] Verificando {url} ...")
    if ctx.on_progress:
        ctx.on_progress(None, "Analisando link...")

    info = probe_yt_dlp(url)
    if info:
        ext_name = info.get("extractor_key") or info.get("extractor") or "yt-dlp"
        ctx.log(f"[motor] Usando yt-dlp ({ext_name})")
        return download_via_yt_dlp_native(
            url=url,
            out_dir=out_dir,
            quality=quality,
            sub_spec=sub_spec,
            embed_subs=embed_subs,
            fragments=fragments,
            overwrite=overwrite,
            max_size_mb=max_size_mb,
            ctx=ctx,
            title_hint=info.get("title"),
            compress_pct=compress_pct,
        )

    ctx.log("[motor] yt-dlp nao extraiu diretamente; usando captura universal de navegador...")
    return download_via_sniffer(
        page_url=url,
        out_dir=out_dir,
        quality=quality,
        audio_pref=audio_pref,
        sub_spec=sub_spec,
        embed_subs=embed_subs,
        fragments=fragments,
        overwrite=overwrite,
        max_size_mb=max_size_mb,
        ctx=ctx,
        compress_pct=compress_pct,
    )
