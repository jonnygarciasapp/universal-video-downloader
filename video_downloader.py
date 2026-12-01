#!/usr/bin/env python3
"""Universal Video Downloader CLI & core media engine (yt-dlp, ffmpeg, 2-pass compression)."""

from __future__ import annotations

import argparse
import concurrent.futures
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
import threading


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
VHSCDN_REFERER = "https://play.vhscdn.to/"
SERVER_PRIORITY = ("mul-aud", "vidplay", "datsav")


@dataclass
class Episode:
    num: str
    slug: str
    ids: str
    title: str


@dataclass
class ServerLink:
    media_type: str  # "sub" or "dub"
    name: str
    sv_id: str
    link_id: str


@dataclass
class VideoVariant:
    name: str
    height: int
    bandwidth: int
    url: str


@dataclass
class AudioTrack:
    name: str
    language: str
    default: bool
    url: str


@dataclass
class HlsSubtitle:
    name: str
    language: str
    default: bool
    url: str


@dataclass
class DownloadContext:
    on_log: Callable[[str], None] = field(default=print)
    on_progress: Callable[[float | None, str], None] | None = None
    cancel_event: threading.Event | None = None
    active_procs: list[subprocess.Popen[str]] = field(default_factory=list)

    def log(self, msg: str) -> None:
        self.on_log(msg)

    def check_cancelled(self) -> None:
        if self.cancel_event and self.cancel_event.is_set():
            raise InterruptedError("Download cancelado pelo usuario.")

    def cancel(self) -> None:
        if self.cancel_event:
            self.cancel_event.set()
        for proc in list(self.active_procs):
            try:
                if proc.poll() is None:
                    proc.terminate()
            except Exception:
                pass


def resolve_tool(name: str) -> str:
    app_dir = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
    for base in (app_dir / "bin", app_dir):
        for suffix in (".exe", ""):
            candidate = base / f"{name}{suffix}"
            if candidate.is_file():
                return str(candidate)
    found = shutil.which(name)
    if found:
        return found
    winget_dir = Path.home() / "AppData" / "Local" / "Microsoft" / "WinGet" / "Links"
    for suffix in (".exe", ""):
        candidate = winget_dir / f"{name}{suffix}"
        if candidate.is_file():
            return str(candidate)
    raise RuntimeError(f"Ferramenta obrigatoria nao encontrada no PATH: {name}")


def no_window_kwargs() -> dict[str, Any]:
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


def http_get(url: str, headers: dict[str, str] | None = None, timeout: int = 20) -> str:
    req_headers = {"User-Agent": USER_AGENT}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def http_get_json(url: str, referer: str, xhr: bool = True) -> dict[str, Any]:
    headers = {"Referer": referer, "Accept": "application/json"}
    if xhr:
        headers["X-Requested-With"] = "XMLHttpRequest"
    raw = http_get(url, headers=headers)
    return json.loads(raw)


def sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip()
    cleaned = re.sub(r"\s+", " ", cleaned).strip(". ")
    return cleaned or "anime"


def parse_watch_page(page_url: str) -> tuple[str, str, str, str | None]:
    """Return (base_origin, anime_id, anime_title, ep_slug_from_url)."""
    parsed = urllib.parse.urlparse(page_url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    ep_match = re.search(r"/ep-([^/?#]+)", parsed.path)
    url_ep_slug = ep_match.group(1) if ep_match else None

    page_html = http_get(page_url)
    id_match = re.search(r'<div[^>]+id="watch-main"[^>]+data-id="(\d+)"', page_html)
    if not id_match:
        raise RuntimeError(
            "Nao foi possivel localizar o ID do anime na pagina. "
            "Verifique se a URL e uma pagina /watch/... valida do aniwaves.tv."
        )
    anime_id = id_match.group(1)

    title_match = re.search(r'<h1[^>]*class="[^"]*d-title[^"]*"[^>]*>(.*?)</h1>', page_html, re.S)
    if title_match:
        title_raw = re.sub(r"<[^>]+>", "", title_match.group(1))
        title = html.unescape(title_raw).strip()
        # Strip trailing " Episode X - ..." if present on watch pages
        title = re.sub(r"\s+Episode\s+\d+.*$", "", title, flags=re.I).strip()
    else:
        t_match = re.search(r"<title>(.*?)</title>", page_html, re.S)
        title = html.unescape(t_match.group(1)).strip() if t_match else f"anime-{anime_id}"
        title = re.sub(r"^Aniwave\s*-\s*", "", title, flags=re.I).strip()

    return origin, anime_id, title, url_ep_slug


def fetch_episodes(origin: str, anime_id: str, referer: str) -> list[Episode]:
    data = http_get_json(f"{origin}/ajax/episode/list/{anime_id}", referer=referer)
    if data.get("status") != 200 or not data.get("result"):
        raise RuntimeError(f"Erro ao obter lista de episodios: {data}")
    ep_html = data["result"]
    episodes: list[Episode] = []
    seen_nums: set[str] = set()
    for tag in re.findall(r"<a\b[^>]*data-ids=[^>]*>", ep_html):
        ids_m = re.search(r'data-ids="([^"]+)"', tag)
        num_m = re.search(r'data-num="([^"]+)"', tag)
        slug_m = re.search(r'data-slug="([^"]+)"', tag)
        title_m = re.search(r'title="([^"]*)"', tag)
        if not (ids_m and num_m):
            continue
        num = html.unescape(num_m.group(1))
        if num in seen_nums:
            continue
        seen_nums.add(num)
        episodes.append(
            Episode(
                num=num,
                slug=html.unescape(slug_m.group(1)) if slug_m else num,
                ids=html.unescape(ids_m.group(1)),
                title=html.unescape(title_m.group(1)) if title_m else "",
            )
        )
    if not episodes:
        raise RuntimeError("Nenhum episodio encontrado para este anime.")
    return episodes


def select_episodes(
    episodes: list[Episode],
    ep_spec: str | None,
    download_all: bool,
    url_ep_slug: str | None,
) -> list[Episode]:
    if download_all:
        return episodes

    if ep_spec:
        wanted: set[str] = set()
        for part in ep_spec.split(","):
            part = part.strip()
            if not part:
                continue
            if "-" in part:
                a, b = part.split("-", 1)
                start, end = int(a), int(b)
                for n in range(min(start, end), max(start, end) + 1):
                    wanted.add(str(n))
            else:
                wanted.add(part)
        selected = [e for e in episodes if e.num in wanted or e.slug in wanted]
        if not selected:
            raise RuntimeError(f"Nenhum episodio correspondente a '{ep_spec}'.")
        return selected

    if url_ep_slug:
        selected = [e for e in episodes if e.slug == url_ep_slug or e.num == url_ep_slug]
        if selected:
            return selected

    return []


def fetch_servers(origin: str, episode: Episode, referer: str) -> list[ServerLink]:
    data = http_get_json(f"{origin}/ajax/server/list?servers={episode.ids}", referer=referer)
    if data.get("status") != 200 or not data.get("result"):
        raise RuntimeError(f"Erro ao obter servidores do ep {episode.num}: {data}")
    sv_html = data["result"]
    servers: list[ServerLink] = []
    for block_m in re.finditer(r'<div class="type" data-type="([^"]+)">(.*?)</div>', sv_html, re.S):
        media_type = block_m.group(1).lower()
        block_html = block_m.group(2)
        for li_m in re.finditer(
            r'<li[^>]*data-sv-id="([^"]+)"[^>]*data-link-id="([^"]+)"[^>]*>(.*?)</li>',
            block_html,
            re.S,
        ):
            sv_id, link_id, raw_name = li_m.groups()
            name = html.unescape(re.sub(r"<[^>]+>", "", raw_name)).strip()
            servers.append(
                ServerLink(
                    media_type=media_type,
                    name=name,
                    sv_id=sv_id,
                    link_id=link_id,
                )
            )
    return servers


def resolve_embed_sources(origin: str, server: ServerLink, referer: str) -> tuple[str, dict[str, Any]]:
    src_data = http_get_json(
        f"{origin}/ajax/sources?id={urllib.parse.quote(server.link_id)}&asi=0&autoPlay=0",
        referer=referer,
    )
    if src_data.get("status") != 200 or not src_data.get("result", {}).get("url"):
        raise RuntimeError(f"Servidor '{server.name}' nao retornou URL de embed.")
    embed_url = src_data["result"]["url"]
    parsed = urllib.parse.urlparse(embed_url)
    if "vhscdn.to" not in parsed.netloc:
        raise RuntimeError(f"Embed '{parsed.netloc}' ({server.name}) nao suportado diretamente.")
    source_id = parsed.path.rstrip("/").split("/")[-1]
    base_dir = parsed.path.rsplit("/", 1)[0] + "/"
    gs_url = f"{parsed.scheme}://{parsed.netloc}{base_dir}getSources?id={urllib.parse.quote(source_id)}"
    gs_data = http_get_json(gs_url, referer=embed_url, xhr=False)
    return embed_url, gs_data


def parse_m3u8_attrs(attr_str: str) -> dict[str, str]:
    attrs: dict[str, str] = {}
    for m in re.finditer(r'([A-Z0-9-]+)=("([^"]*)"|([^,]*))', attr_str):
        key = m.group(1)
        val = m.group(3) if m.group(3) is not None else (m.group(4) or "")
        attrs[key] = val
    return attrs


def parse_master_m3u8(
    m3u8_url: str, referer: str
) -> tuple[list[VideoVariant], list[AudioTrack], list[HlsSubtitle]]:
    text = http_get(m3u8_url, headers={"Referer": referer})
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    variants: list[VideoVariant] = []
    audios: list[AudioTrack] = []
    subs: list[HlsSubtitle] = []

    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("#EXT-X-MEDIA:"):
            attrs = parse_m3u8_attrs(line[len("#EXT-X-MEDIA:") :])
            media_type = attrs.get("TYPE")
            if media_type == "AUDIO" and attrs.get("URI"):
                audios.append(
                    AudioTrack(
                        name=attrs.get("NAME", ""),
                        language=attrs.get("LANGUAGE", ""),
                        default=attrs.get("DEFAULT", "").upper() == "YES",
                        url=urllib.parse.urljoin(m3u8_url, attrs["URI"]),
                    )
                )
            elif media_type == "SUBTITLES" and attrs.get("URI"):
                subs.append(
                    HlsSubtitle(
                        name=attrs.get("NAME", ""),
                        language=attrs.get("LANGUAGE", ""),
                        default=attrs.get("DEFAULT", "").upper() == "YES",
                        url=urllib.parse.urljoin(m3u8_url, attrs["URI"]),
                    )
                )
        elif line.startswith("#EXT-X-STREAM-INF:"):
            attrs = parse_m3u8_attrs(line[len("#EXT-X-STREAM-INF:") :])
            if i + 1 < len(lines) and not lines[i + 1].startswith("#"):
                uri = lines[i + 1]
                res = attrs.get("RESOLUTION", "")
                height = int(res.split("x")[1]) if "x" in res else 0
                bw = int(attrs.get("BANDWIDTH", "0") or 0)
                name = attrs.get("NAME") or (f"{height}p" if height else str(bw))
                variants.append(
                    VideoVariant(
                        name=name,
                        height=height,
                        bandwidth=bw,
                        url=urllib.parse.urljoin(m3u8_url, uri),
                    )
                )
                i += 1
        i += 1

    variants.sort(key=lambda v: (v.height, v.bandwidth))
    return variants, audios, subs


def pick_video_variant(variants: list[VideoVariant], quality: str) -> VideoVariant:
    if not variants:
        raise RuntimeError("Nenhuma variante de video encontrada no m3u8.")
    q = quality.lower().strip()
    if q in ("best", "max", "highest"):
        return variants[-1]
    target = int(re.sub(r"\D", "", q) or 1080)
    eligible = [v for v in variants if v.height <= target]
    return eligible[-1] if eligible else variants[0]


def pick_audio_track(audios: list[AudioTrack], audio_pref: str | None) -> AudioTrack | None:
    if not audios:
        return None
    if audio_pref:
        pref = audio_pref.lower().strip()
        for a in audios:
            if pref == a.language.lower() or pref == a.name.lower():
                return a
        for a in audios:
            if pref in a.language.lower() or pref in a.name.lower():
                return a
        print(
            f"[aviso] Audio '{audio_pref}' nao encontrado. Disponiveis: "
            + ", ".join(f"{a.name} ({a.language})" for a in audios)
        )
    for a in audios:
        if a.default:
            return a
    return audios[0]


def run_yt_dlp(
    url: str,
    out_path: Path,
    referer: str,
    fragments: int,
    ctx: DownloadContext | None = None,
    stage_label: str = "Baixando",
) -> None:
    yt_dlp_bin = resolve_tool("yt-dlp")
    cmd = [
        yt_dlp_bin,
        "--newline",
        "--no-part",
        "-N",
        str(fragments),
        "--referer",
        referer,
        "-o",
        str(out_path),
        url,
    ]
    if ctx is None:
        subprocess.run(cmd, check=True, **no_window_kwargs())
        return

    ctx.check_cancelled()
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        **no_window_kwargs(),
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
                    detail += f" ({speed}"
                    if eta and eta != "Unknown":
                        detail += f", ETA {eta}"
                    detail += ")"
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


def fetch_with_retry(url: str, referer: str, retries: int = 4) -> str:
    for attempt in range(retries):
        try:
            return http_get(url, headers={"Referer": referer})
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 500, 502, 503, 504) and attempt + 1 < retries:
                time.sleep(1.0 * (attempt + 1))
                continue
            raise
        except Exception:
            if attempt + 1 < retries:
                time.sleep(0.5 * (attempt + 1))
                continue
            raise
    raise RuntimeError(f"Falha ao baixar {url}")


def download_hls_vtt(
    sub_m3u8_url: str,
    referer: str,
    max_workers: int = 4,
    ctx: DownloadContext | None = None,
) -> str:
    pl = fetch_with_retry(sub_m3u8_url, referer)
    segs = [
        urllib.parse.urljoin(sub_m3u8_url, line.strip())
        for line in pl.splitlines()
        if line.strip() and not line.startswith("#")
    ]
    if not segs:
        raise RuntimeError("Playlist de legenda vazia.")

    def _fetch(u: str) -> str:
        if ctx:
            ctx.check_cancelled()
        return fetch_with_retry(u, referer)

    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        chunks = list(pool.map(_fetch, segs))

    out_lines: list[str] = ["WEBVTT", ""]
    seen_cues: set[str] = set()
    for chunk in chunks:
        # Strip WEBVTT header and X-TIMESTAMP-MAP lines
        body_lines = chunk.replace("\r\n", "\n").split("\n")
        idx = 0
        while idx < len(body_lines) and (
            body_lines[idx].startswith("WEBVTT")
            or body_lines[idx].startswith("X-TIMESTAMP-MAP")
            or body_lines[idx].strip() == ""
        ):
            idx += 1
        blocks = "\n".join(body_lines[idx:]).strip().split("\n\n")
        for block in blocks:
            b = block.strip()
            if not b or b in seen_cues:
                continue
            seen_cues.add(b)
            out_lines.append(b)
            out_lines.append("")

    return "\n".join(out_lines)


def download_subtitles(
    tracks: list[dict[str, Any]],
    hls_subs: list[HlsSubtitle],
    sub_spec: str,
    out_stem: Path,
    embed_subs: bool,
    ctx: DownloadContext | None = None,
) -> list[tuple[str, Path]]:
    log = ctx.log if ctx else print
    spec = sub_spec.lower().strip()
    if (not tracks and not hls_subs) or spec in ("none", "off", "false", "0", ""):
        return []

    wanted = [s.strip() for s in spec.split(",") if s.strip()]
    match_all = "all" in wanted
    saved: list[tuple[str, Path]] = []
    used_names: set[str] = set()

    def unique_tag(raw: str) -> str:
        tag = sanitize_filename(raw.lower())
        if tag in used_names:
            idx = 2
            while f"{tag}_{idx}" in used_names:
                idx += 1
            tag = f"{tag}_{idx}"
        used_names.add(tag)
        return tag

    direct_ok = 0
    for t in tracks:
        if t.get("kind") == "thumbnails":
            continue
        file_url = t.get("file")
        if not file_url:
            continue
        label = str(t.get("label") or "sub").strip()
        fname_hint = Path(urllib.parse.urlparse(file_url).path).stem.lower()
        if not (match_all or any(w in label.lower() or w in fname_hint for w in wanted)):
            continue
        try:
            content = http_get(file_url, headers={"Referer": VHSCDN_REFERER})
            tag = unique_tag(label)
            sub_path = Path(f"{out_stem}.{tag}.vtt")
            sub_path.write_text(content, encoding="utf-8")
            saved.append((label, sub_path))
            direct_ok += 1
            if not embed_subs:
                log(f"  [legenda] {sub_path.name}")
        except Exception:
            pass

    if direct_ok == 0 and hls_subs:
        include_extra = match_all or any(k in spec for k in ("forced", "sdh", "dubtitle"))
        for hs in hls_subs:
            if ctx:
                ctx.check_cancelled()
            name_lower = hs.name.lower()
            if not include_extra and any(k in name_lower for k in ("forced", "sdh", "dubtitle")):
                continue
            haystack = f"{hs.language} {hs.name}".lower()
            if not (match_all or any(w in haystack for w in wanted)):
                continue
            try:
                content = download_hls_vtt(hs.url, VHSCDN_REFERER, ctx=ctx)
                label = f"{hs.language}_{hs.name}" if hs.name else hs.language
                tag = unique_tag(label)
                sub_path = Path(f"{out_stem}.{tag}.vtt")
                sub_path.write_text(content, encoding="utf-8")
                saved.append((hs.name or hs.language, sub_path))
                if not embed_subs:
                    log(f"  [legenda] {sub_path.name}")
            except InterruptedError:
                raise
            except Exception as exc:
                log(f"  [aviso] Falha ao baixar legenda {hs.name} ({hs.language}): {exc}")

    return saved


def mux_media(
    video_path: Path,
    audio_path: Path | None,
    sub_files: list[tuple[str, Path]],
    final_path: Path,
    embed_subs: bool,
) -> None:
    ffmpeg_bin = resolve_tool("ffmpeg")
    cmd = [ffmpeg_bin, "-y", "-i", str(video_path)]
    if audio_path:
        cmd += ["-i", str(audio_path)]

    embedded_subs = sub_files if embed_subs else []
    for _, sp in embedded_subs:
        cmd += ["-i", str(sp)]

    cmd += ["-map", "0:v:0"]
    if audio_path:
        cmd += ["-map", "1:a:0"]
        next_idx = 2
    else:
        cmd += ["-map", "0:a?"]
        next_idx = 1

    for idx, _ in enumerate(embedded_subs):
        cmd += ["-map", f"{next_idx + idx}:0"]

    cmd += ["-c:v", "copy", "-c:a", "copy"]
    if embedded_subs:
        cmd += ["-c:s", "mov_text"]
        for idx, (label, _) in enumerate(embedded_subs):
            cmd += [f"-metadata:s:s:{idx}", f"title={label}"]
    cmd += ["-movflags", "+faststart", str(final_path)]

    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, **no_window_kwargs())


def probe_media(media_path: Path) -> tuple[float, int, bool, bool]:
    """Return (duration_seconds, video_height, has_audio, has_subs)."""
    ffprobe_bin = resolve_tool("ffprobe")
    out = subprocess.check_output(
        [
            ffprobe_bin,
            "-v",
            "error",
            "-show_entries",
            "format=duration:stream=codec_type,height",
            "-of",
            "json",
            str(media_path),
        ],
        text=True,
        encoding="utf-8",
        errors="replace",
        **no_window_kwargs(),
    )
    info = json.loads(out)
    duration = float((info.get("format") or {}).get("duration") or 0.0)
    height = 0
    has_audio = False
    has_subs = False
    for st in info.get("streams") or []:
        ctype = st.get("codec_type")
        if ctype == "video" and not height:
            height = int(st.get("height") or 0)
        elif ctype == "audio":
            has_audio = True
        elif ctype == "subtitle":
            has_subs = True
    return duration, height, has_audio, has_subs


def run_ffmpeg_progress(
    cmd: list[str],
    duration: float,
    ctx: DownloadContext,
    stage_label: str,
) -> None:
    ctx.check_cancelled()
    full_cmd = [cmd[0], "-y", "-loglevel", "error", "-nostats", "-progress", "pipe:1", *cmd[1:]]
    proc = subprocess.Popen(
        full_cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        **no_window_kwargs(),
    )
    ctx.active_procs.append(proc)
    other_lines: list[str] = []
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            ctx.check_cancelled()
            s = line.strip()
            if s.startswith("out_time_us=") and duration > 0 and ctx.on_progress:
                try:
                    us = int(s.split("=", 1)[1])
                    pct = min(100.0, max(0.0, (us / (duration * 1_000_000.0)) * 100.0))
                    ctx.on_progress(pct, f"{stage_label}: {pct:.1f}%")
                except ValueError:
                    pass
            elif "=" not in s and s:
                other_lines.append(s)
        ret = proc.wait()
        ctx.check_cancelled()
        if ret != 0:
            raise subprocess.CalledProcessError(ret, full_cmd, stderr="\n".join(other_lines[-20:]))
    finally:
        if proc in ctx.active_procs:
            ctx.active_procs.remove(proc)


def compress_video(
    media_path: Path,
    max_mb: float | None = None,
    compress_pct: float | None = None,
    ctx: DownloadContext | None = None,
) -> None:
    ctx = ctx or DownloadContext()
    orig_bytes = media_path.stat().st_size
    if compress_pct is not None:
        pct = max(5.0, min(90.0, float(compress_pct)))
        limit_bytes = int(orig_bytes * (1.0 - pct / 100.0))
        target_bytes = int(limit_bytes * 0.98)
        goal_desc = f"-{pct:.0f}% (~{limit_bytes / 1_000_000:.1f} MB)"
    elif max_mb is not None:
        limit_bytes = int(max_mb * 1_000_000)
        if orig_bytes <= limit_bytes:
            ctx.log(
                f"  [compactacao] Arquivo ja tem {orig_bytes / 1_000_000:.1f} MB "
                f"(<= {max_mb:.0f} MB), mantendo original."
            )
            return
        target_bytes = int(limit_bytes * 0.94)
        goal_desc = f"< {max_mb:.0f} MB"
    else:
        return

    duration, orig_height, has_audio, has_subs = probe_media(media_path)
    if duration <= 0:
        raise RuntimeError("Nao foi possivel ler a duracao do video para compactacao.")

    ffmpeg_bin = resolve_tool("ffmpeg")
    total_kbps = (target_bytes * 8.0) / (duration * 1000.0)

    if not has_audio:
        audio_kbps = 0
    elif total_kbps >= 1200:
        audio_kbps = 128
    elif total_kbps >= 600:
        audio_kbps = 96
    elif total_kbps >= 320:
        audio_kbps = 64
    else:
        audio_kbps = 48

    video_kbps = max(80, int(total_kbps - audio_kbps))
    if video_kbps >= 900:
        cap_h = orig_height
    elif video_kbps >= 450:
        cap_h = min(orig_height, 720) if orig_height else 720
    elif video_kbps >= 220:
        cap_h = min(orig_height, 540) if orig_height else 540
    else:
        cap_h = min(orig_height, 480) if orig_height else 480

    ctx.log(
        f"  [compactacao] {orig_bytes / 1_000_000:.1f} MB -> alvo {goal_desc} "
        f"({cap_h or '?'}p, video {video_kbps} kbps, audio {audio_kbps} kbps)..."
    )

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        pass_log = tmp / "x264_2pass"
        tmp_out = tmp / "compressed.mp4"

        for attempt in range(2):
            vf_args = ["-vf", f"scale=-2:{cap_h}"] if (orig_height and cap_h < orig_height) else []
            v_args = [
                "-c:v",
                "libx264",
                "-preset",
                "slow",
                "-tune",
                "animation",
                "-pix_fmt",
                "yuv420p",
                "-b:v",
                f"{video_kbps}k",
                "-maxrate",
                f"{int(video_kbps * 1.45)}k",
                "-bufsize",
                f"{int(video_kbps * 2)}k",
                *vf_args,
            ]

            pass1_cmd = [
                ffmpeg_bin,
                "-i",
                str(media_path),
                *v_args,
                "-pass",
                "1",
                "-passlogfile",
                str(pass_log),
                "-an",
                "-sn",
                "-f",
                "mp4",
                os.devnull,
            ]
            run_ffmpeg_progress(pass1_cmd, duration, ctx, "Compactando (passo 1/2)")

            pass2_cmd = [
                ffmpeg_bin,
                "-i",
                str(media_path),
                "-map",
                "0:v:0",
                "-map",
                "0:a?",
                "-map",
                "0:s?",
                *v_args,
                "-pass",
                "2",
                "-passlogfile",
                str(pass_log),
            ]
            if has_audio:
                pass2_cmd += ["-c:a", "aac", "-b:a", f"{audio_kbps}k", "-ac", "2"]
            if has_subs:
                pass2_cmd += ["-c:s", "copy"]
            pass2_cmd += ["-movflags", "+faststart", str(tmp_out)]
            run_ffmpeg_progress(pass2_cmd, duration, ctx, "Compactando (passo 2/2)")

            new_bytes = tmp_out.stat().st_size
            # Enforce strict ceiling only for max_mb mode, or allow slight +-3% tolerance for pct mode
            if max_mb is None or new_bytes <= limit_bytes:
                shutil.move(str(tmp_out), str(media_path))
                real_pct = (1.0 - (new_bytes / orig_bytes)) * 100.0 if orig_bytes else 0.0
                ctx.log(
                    f"  [compactacao] Concluido: {orig_bytes / 1_000_000:.1f} MB -> "
                    f"{new_bytes / 1_000_000:.1f} MB (-{real_pct:.1f}%)"
                )
                return

            if attempt == 0:
                ratio = (limit_bytes * 0.90) / new_bytes
                video_kbps = max(64, int(video_kbps * ratio))
                if cap_h > 480:
                    cap_h = 480
                ctx.log(
                    f"  [compactacao] Ficou em {new_bytes / 1_000_000:.1f} MB; "
                    f"reajustando para {video_kbps} kbps..."
                )

        raise RuntimeError(
            f"Nao foi possivel reduzir o arquivo abaixo de {max_mb:.0f} MB "
            f"(resultado: {tmp_out.stat().st_size / 1_000_000:.1f} MB)."
        )


def compress_under_size(
    media_path: Path,
    max_mb: float,
    ctx: DownloadContext | None = None,
) -> None:
    compress_video(media_path, max_mb=max_mb, ctx=ctx)


def download_episode(
    origin: str,
    anime_title: str,
    episode: Episode,
    watch_url: str,
    args: argparse.Namespace,
    ctx: DownloadContext | None = None,
) -> Path | None:
    ctx = ctx or DownloadContext()
    ctx.check_cancelled()
    servers = fetch_servers(origin, episode, referer=watch_url)
    typed = [s for s in servers if s.media_type == args.type]
    if not typed:
        raise RuntimeError(
            f"Nenhum servidor '{args.type}' disponivel para o episodio {episode.num}."
        )

    if args.server == "auto":
        ordered = []
        for pref in SERVER_PRIORITY:
            ordered.extend([s for s in typed if s.name.lower() == pref])
        ordered.extend([s for s in typed if s.name.lower() not in SERVER_PRIORITY])
    else:
        ordered = [s for s in typed if s.name.lower() == args.server.lower()]
        if not ordered:
            avail = ", ".join(s.name for s in typed)
            raise RuntimeError(f"Servidor '{args.server}' nao encontrado. Disponiveis: {avail}")

    embed_url = ""
    gs_data: dict[str, Any] = {}
    chosen_server: ServerLink | None = None
    last_err: Exception | None = None

    for srv in ordered:
        ctx.check_cancelled()
        try:
            embed_url, gs_data = resolve_embed_sources(origin, srv, referer=watch_url)
            chosen_server = srv
            break
        except Exception as exc:
            last_err = exc

    if not chosen_server:
        raise RuntimeError(f"Nenhum servidor suportado funcionou: {last_err}")

    sources = gs_data.get("sources")
    tracks = gs_data.get("tracks") or []

    out_dir = Path(args.out) / sanitize_filename(anime_title)
    out_dir.mkdir(parents=True, exist_ok=True)
    ep_num_fmt = episode.num.zfill(2) if episode.num.isdigit() else sanitize_filename(episode.num)
    base_name = f"{sanitize_filename(anime_title)} - Ep {ep_num_fmt} [{args.type.upper()}]"
    final_mp4 = out_dir / f"{base_name}.mp4"

    max_size_mb = getattr(args, "max_size_mb", None)
    compress_pct = getattr(args, "compress_pct", None)

    if final_mp4.exists() and not args.overwrite:
        if compress_pct:
            ctx.log(f"[compactando] Compactando arquivo existente ({final_mp4.name}) em -{compress_pct:.0f}%...")
            compress_video(final_mp4, compress_pct=compress_pct, ctx=ctx)
            ctx.log(f"[concluido] {final_mp4}")
        elif max_size_mb and final_mp4.stat().st_size > int(max_size_mb * 1_000_000):
            ctx.log(f"[compactando] Arquivo existente ({final_mp4.name}) excede {max_size_mb:.0f} MB...")
            compress_video(final_mp4, max_mb=max_size_mb, ctx=ctx)
            ctx.log(f"[concluido] {final_mp4}")
        else:
            ctx.log(f"[pulando] Ja existe: {final_mp4}")
        return final_mp4

    ctx.log(f"\n=== Episodio {episode.num} ({chosen_server.name} / {args.type.upper()}) ===")

    if isinstance(sources, dict):
        pref_keys = ["HD", "HQ", "SD"] if args.quality in ("best", "1080", "720") else ["HQ", "SD", "HD"]
        mp4_url = None
        for k in pref_keys:
            vals = sources.get(k)
            if isinstance(vals, list) and vals:
                mp4_url = vals[0]
                break
        if not mp4_url:
            raise RuntimeError(f"Fonte MP4 vazia em {chosen_server.name}: {sources}")
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_mp4 = Path(tmpdir) / "video.mp4"
            run_yt_dlp(mp4_url, tmp_mp4, referer=VHSCDN_REFERER, fragments=args.fragments, ctx=ctx, stage_label=f"Ep {episode.num} MP4")
            ctx.check_cancelled()
            sub_files = download_subtitles(tracks, [], args.sub, out_dir / base_name, args.embed_subs, ctx=ctx)
            if args.embed_subs and sub_files:
                if ctx.on_progress:
                    ctx.on_progress(None, f"Ep {episode.num}: embutindo legendas...")
                mux_media(tmp_mp4, None, sub_files, final_mp4, embed_subs=True)
                for _, sp in sub_files:
                    sp.unlink(missing_ok=True)
            else:
                shutil.move(str(tmp_mp4), str(final_mp4))
        if compress_pct or max_size_mb:
            compress_video(final_mp4, max_mb=max_size_mb, compress_pct=compress_pct, ctx=ctx)
        ctx.log(f"[concluido] {final_mp4}")
        return final_mp4

    if not isinstance(sources, str) or not sources:
        raise RuntimeError(f"Formato de fonte inesperado: {sources!r}")

    variants, audios, hls_subs = parse_master_m3u8(sources, referer=VHSCDN_REFERER)
    if variants:
        variant = pick_video_variant(variants, args.quality)
        video_url = variant.url
        ctx.log(f"  [video] {variant.name} ({variant.height}p)")
    else:
        video_url = sources
        ctx.log("  [video] playlist direta")

    default_audio = args.audio or ("Japanese" if args.type == "sub" else None)
    audio = pick_audio_track(audios, default_audio)
    if audio:
        ctx.log(f"  [audio] {audio.name} ({audio.language})")

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        tmp_video = tmp / "video.mp4"
        run_yt_dlp(video_url, tmp_video, referer=VHSCDN_REFERER, fragments=args.fragments, ctx=ctx, stage_label=f"Ep {episode.num} Video")

        tmp_audio: Path | None = None
        if audio:
            tmp_audio = tmp / "audio.m4a"
            run_yt_dlp(audio.url, tmp_audio, referer=VHSCDN_REFERER, fragments=args.fragments, ctx=ctx, stage_label=f"Ep {episode.num} Audio")

        ctx.check_cancelled()
        if ctx.on_progress:
            ctx.on_progress(None, f"Ep {episode.num}: baixando legendas...")
        sub_files = download_subtitles(tracks, hls_subs, args.sub, out_dir / base_name, args.embed_subs, ctx=ctx)

        if tmp_audio or (args.embed_subs and sub_files):
            ctx.log("  [ffmpeg] combinando video/audio...")
            if ctx.on_progress:
                ctx.on_progress(None, f"Ep {episode.num}: combinando com ffmpeg...")
            mux_media(tmp_video, tmp_audio, sub_files, final_mp4, embed_subs=args.embed_subs)
            if args.embed_subs:
                for _, sp in sub_files:
                    sp.unlink(missing_ok=True)
        else:
            shutil.move(str(tmp_video), str(final_mp4))

    if compress_pct or max_size_mb:
        compress_video(final_mp4, max_mb=max_size_mb, compress_pct=compress_pct, ctx=ctx)

    ctx.log(f"[concluido] {final_mp4}")
    return final_mp4


def list_info(
    origin: str,
    anime_title: str,
    episodes: list[Episode],
    target_eps: list[Episode],
    watch_url: str,
    args: argparse.Namespace,
) -> None:
    print(f"Anime: {anime_title}")
    print(f"Episodios disponiveis ({len(episodes)}): " + ", ".join(e.num for e in episodes))
    ep = target_eps[0] if target_eps else episodes[0]
    print(f"\nServidores para Episodio {ep.num}:")
    servers = fetch_servers(origin, ep, referer=watch_url)
    for s in servers:
        print(f"  - [{s.media_type.upper()}] {s.name} (sv-id={s.sv_id})")

    # Inspect streams of preferred server
    typed = [s for s in servers if s.media_type == args.type]
    for pref in (SERVER_PRIORITY if args.server == "auto" else (args.server.lower(),)):
        match = next((s for s in typed if s.name.lower() == pref), None)
        if not match:
            continue
        try:
            _, gs = resolve_embed_sources(origin, match, referer=watch_url)
            src = gs.get("sources")
            tracks = gs.get("tracks") or []
            print(f"\nDetalhes do servidor {match.name} ({args.type.upper()}):")
            if isinstance(src, str):
                variants, audios, hls_subs = parse_master_m3u8(src, referer=VHSCDN_REFERER)
                print("  Qualidades:", ", ".join(f"{v.name}({v.height}p)" for v in variants) or "direta")
                if audios:
                    print("  Audios:", ", ".join(f"{a.name}[{a.language}]" for a in audios))
                if hls_subs:
                    print("  Legendas HLS:", ", ".join(f"{s.name}[{s.language}]" for s in hls_subs))
            elif isinstance(src, dict):
                print("  Qualidades MP4:", ", ".join(src.keys()))
            subs = [f"{t.get('label')}" for t in tracks if t.get("kind") != "thumbnails"]
            if subs:
                print("  Legendas:", ", ".join(subs))
            break
        except Exception as exc:
            print(f"  [aviso] {match.name}: {exc}")


def check_dependencies() -> None:
    for tool in ("yt-dlp", "ffmpeg", "ffprobe"):
        resolve_tool(tool)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Baixa episodios de animes do aniwaves.tv (video, audio e legendas)."
    )
    p.add_argument("url", help="URL do anime ou episodio no aniwaves.tv")
    p.add_argument("--ep", help="Episodio(s) para baixar: ex. '1', '1-5', '1,3,7'")
    p.add_argument("--all", action="store_true", help="Baixar todos os episodios disponiveis")
    p.add_argument("--type", choices=("sub", "dub"), default="sub", help="Tipo (padrao: sub)")
    p.add_argument(
        "--server",
        default="auto",
        help="Servidor: auto, mul-aud, vidplay, datsav (padrao: auto)",
    )
    p.add_argument("--quality", default="best", help="Qualidade: best, 1080, 720, 480, 360")
    p.add_argument("--audio", help="Idioma/nome do audio no MuL-AuD (ex: Japanese, Brazil, English)")
    p.add_argument(
        "--sub",
        default="brazil",
        help="Legendas .vtt para baixar: ex. 'brazil', 'por', 'eng', 'all', 'none' (padrao: brazil)",
    )
    p.add_argument(
        "--embed-subs",
        action="store_true",
        help="Embutir legendas dentro do .mp4 em vez de salvar arquivos .vtt separados",
    )
    p.add_argument("--out", default="downloads", help="Pasta de saida (padrao: ./downloads)")
    p.add_argument("-N", "--fragments", type=int, default=4, help="Conexoes paralelas HLS (padrao: 4)")
    p.add_argument(
        "--compress-pct",
        type=float,
        default=None,
        help="Compactar o MP4 final reduzindo esta porcentagem do tamanho (ex: 40 para -40%%)",
    )
    p.add_argument(
        "--max-size-mb",
        type=float,
        default=None,
        help="Compactar o MP4 final para ficar abaixo deste tamanho em MB (ex: 100)",
    )
    p.add_argument("--overwrite", action="store_true", help="Sobrescrever arquivos existentes")
    p.add_argument("--list", action="store_true", help="Apenas listar episodios, servidores e faixas")
    return p


def main() -> int:
    args = build_parser().parse_args()
    try:
        if not args.list:
            check_dependencies()
        import universal_extractor as universal_dl

        if not universal_dl.is_aniwaves_url(args.url):
            if args.list:
                info = universal_dl.analyze_any_url(args.url)
                print(info["summary"])
                return 0
            universal_dl.download_any_url(
                url=args.url,
                out_dir=Path(args.out),
                quality=args.quality,
                audio_pref=args.audio,
                sub_spec=args.sub,
                embed_subs=args.embed_subs,
                fragments=args.fragments,
                overwrite=args.overwrite,
                max_size_mb=args.max_size_mb,
                compress_pct=args.compress_pct,
            )
            return 0

        origin, anime_id, anime_title, url_ep_slug = parse_watch_page(args.url)
        episodes = fetch_episodes(origin, anime_id, referer=args.url)
        target_eps = select_episodes(episodes, args.ep, args.all, url_ep_slug)

        if args.list or not target_eps:
            list_info(origin, anime_title, episodes, target_eps, args.url, args)
            if not args.list and not target_eps:
                print("\nDica: informe uma URL com /ep-X ou use --ep 1 / --ep 1-5 / --all para baixar.")
            return 0

        for ep in target_eps:
            download_episode(origin, anime_title, ep, args.url, args)
        return 0
    except KeyboardInterrupt:
        print("\nCancelado pelo usuario.")
        return 130
    except Exception as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
