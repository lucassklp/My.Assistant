"""
Música do YouTube: busca (yt-dlp), download + decodificação em paralelo (ffmpeg) e cache no disco.

    track = await asyncio.to_thread(search, "garota de ipanema")
    async for pcm in stream_pcm(track):   # PCM int16 mono a config.MUSIC_SAMPLE_RATE
        ...

Cache miss: yt-dlp manda o áudio para o stdout; um "pump" grava cada bloco em <id>.audio.part e
também no stdin do ffmpeg, que já decodifica. O PCM começa a sair antes do download terminar.
Cache hit: o ffmpeg lê direto de <id>.audio.
"""
import asyncio
import json
import logging
import os
import re
import sys
import time
from dataclasses import dataclass
from typing import AsyncIterator

import yt_dlp

import config

log = logging.getLogger("music")

READ_CHUNK = 64 * 1024


@dataclass
class Track:
    id: str
    title: str
    duration: float | None

    @property
    def url(self) -> str:
        return f"https://www.youtube.com/watch?v={self.id}"


# --- busca ----------------------------------------------------------------------------
def search(query: str) -> Track | None:
    """Melhor resultado do YouTube para a busca (bloqueante: chame em asyncio.to_thread)."""
    opts = {"quiet": True, "no_warnings": True, "extract_flat": True, "skip_download": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"ytsearch{config.MUSIC_SEARCH_RESULTS}:{query}", download=False)
    entries = [e for e in (info or {}).get("entries") or [] if e and e.get("id")]
    for e in entries:
        dur = e.get("duration")
        if e.get("live_status") in ("is_live", "is_upcoming"):
            continue
        if dur is not None and not (30 <= dur <= config.MUSIC_MAX_DURATION_S):
            continue  # vinheta curta ou "1 hora de músicas"
        return Track(e["id"], e.get("title") or query, dur)
    return None


# Trechos de título que não fazem sentido falados: "(Official Video)", "[Clipe Oficial]", "4K"...
_NOISE_WORDS = (
    r"official|oficial|video|v[ií]deo|clipe|clip|lyrics?|letra|legendad[oa]|audio|[áa]udio|visuali[sz]er|"
    r"hd|hq|4k|1080p|720p|remaster(ed)?|ao vivo|live|music video|mv|karaok[eê]"
)
_BRACKETS = re.compile(r"[\(\[\{【]([^\)\]\}】]*)[\)\]\}】]")
_NOISE_TAIL = re.compile(rf"\s*[-–|/]\s*(?:{_NOISE_WORDS})(?:\s+(?:{_NOISE_WORDS}))*\s*$", re.IGNORECASE)
_NOISE_INSIDE = re.compile(rf"\b(?:{_NOISE_WORDS})\b", re.IGNORECASE)


def spoken_title(title: str) -> str:
    """'Tom Jobim | Garota de Ipanema (Official Video) [4K]' -> 'Tom Jobim, Garota de Ipanema'."""

    def drop_noise(m: re.Match) -> str:
        inside = m.group(1)
        return "" if _NOISE_INSIDE.search(inside) or not inside.strip() else m.group(0)

    t = _BRACKETS.sub(drop_noise, title)
    t = re.sub(r"#\w+", "", t)  # hashtags
    t = _NOISE_TAIL.sub("", t)
    t = re.sub(r"\s*[|•·]\s*", ", ", t)
    t = re.sub(r"\s+-\s+", ", ", t)
    t = t.replace('"', "").replace("“", "").replace("”", "")
    t = re.sub(r"\s+", " ", t).strip(" ,-–|")
    t = re.sub(r"(,\s*)+", ", ", t)
    return t or title


# --- cache ----------------------------------------------------------------------------
def _cache_path(track_id: str, ext: str = ".audio") -> str:
    return os.path.join(config.MUSIC_CACHE_DIR, f"{track_id}{ext}")


def cached(track: Track) -> str | None:
    path = _cache_path(track.id)
    return path if os.path.exists(path) else None


def prune_cache():
    """Apaga as músicas tocadas há mais tempo até o cache caber em MUSIC_CACHE_MAX_MB."""
    limit = config.MUSIC_CACHE_MAX_MB * 1024 * 1024
    if limit <= 0 or not os.path.isdir(config.MUSIC_CACHE_DIR):
        return
    files = []
    for name in os.listdir(config.MUSIC_CACHE_DIR):
        if name.endswith(".audio"):
            p = os.path.join(config.MUSIC_CACHE_DIR, name)
            files.append((os.path.getmtime(p), os.path.getsize(p), p))
    total = sum(f[1] for f in files)
    for _, size, p in sorted(files):
        if total <= limit:
            break
        for extra in (p, p[: -len(".audio")] + ".json"):
            try:
                os.remove(extra)
            except FileNotFoundError:
                pass
        total -= size
        log.info("cache: removido %s", os.path.basename(p))


# --- reprodução -----------------------------------------------------------------------
def _ffmpeg_args(source: str) -> list[str]:
    return [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin",
        "-i", source,
        "-vn", "-af", f"volume={config.MUSIC_VOLUME}",
        "-f", "s16le", "-acodec", "pcm_s16le", "-ac", "1", "-ar", str(config.MUSIC_SAMPLE_RATE),
        "pipe:1",
    ]


async def _kill(proc: asyncio.subprocess.Process | None):
    if proc and proc.returncode is None:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        await proc.wait()


async def _pump(track: Track, ytdlp: asyncio.subprocess.Process, ffmpeg: asyncio.subprocess.Process):
    """yt-dlp stdout -> arquivo .part + stdin do ffmpeg. Fecha o cache quando o download termina."""
    part = _cache_path(track.id, ".audio.part")
    ok = False
    t0 = time.perf_counter()
    try:
        with open(part, "wb") as f:
            feeding = True
            while chunk := await ytdlp.stdout.read(READ_CHUNK):
                f.write(chunk)
                if feeding:
                    try:
                        ffmpeg.stdin.write(chunk)
                        await ffmpeg.stdin.drain()
                    except (BrokenPipeError, ConnectionResetError):
                        feeding = False  # ffmpeg saiu; continua só baixando para o cache
        rc = await ytdlp.wait()
        if rc != 0:
            err = (await ytdlp.stderr.read()).decode(errors="replace").strip()
            raise RuntimeError(f"yt-dlp saiu com código {rc}: {err[-300:]}")
        ok = os.path.getsize(part) > 0
        if ok:
            os.replace(part, _cache_path(track.id))
            with open(_cache_path(track.id, ".json"), "w", encoding="utf-8") as f:
                json.dump({"id": track.id, "title": track.title, "duration": track.duration}, f, ensure_ascii=False)
            log.info("download concluído em %.1fs (%.1f MB) -> cache", time.perf_counter() - t0,
                     os.path.getsize(_cache_path(track.id)) / 1e6)
            prune_cache()
    finally:
        if ffmpeg.stdin and not ffmpeg.stdin.is_closing():
            ffmpeg.stdin.close()
        if not ok:
            try:
                os.remove(part)
            except FileNotFoundError:
                pass


async def stream_pcm(track: Track) -> AsyncIterator[bytes]:
    """PCM int16 mono a MUSIC_SAMPLE_RATE, o mais rápido possível (quem consome dita o ritmo)."""
    os.makedirs(config.MUSIC_CACHE_DIR, exist_ok=True)
    ytdlp = ffmpeg = None
    pump: asyncio.Task | None = None
    path = cached(track)
    try:
        if path:
            log.info("cache hit: %s", track.id)
            os.utime(path)  # LRU
            ffmpeg = await asyncio.create_subprocess_exec(
                *_ffmpeg_args(path), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
        else:
            log.info("baixando %s enquanto toca", track.url)
            ytdlp = await asyncio.create_subprocess_exec(
                sys.executable, "-m", "yt_dlp", "-q", "--no-warnings", "--no-playlist",
                "-f", "bestaudio/best", "--js-runtimes", config.MUSIC_JS_RUNTIME,
                "-o", "-", track.url,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
            ffmpeg = await asyncio.create_subprocess_exec(
                *_ffmpeg_args("pipe:0"),
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
            pump = asyncio.create_task(_pump(track, ytdlp, ffmpeg))

        carry = b""
        while chunk := await ffmpeg.stdout.read(READ_CHUNK):
            data = carry + chunk
            cut = len(data) - (len(data) % 2)
            carry = data[cut:]
            if cut:
                yield data[:cut]
        rc = await ffmpeg.wait()
        if pump:
            await pump  # propaga erro do download (ex.: vídeo indisponível)
        if rc != 0:
            err = (await ffmpeg.stderr.read()).decode(errors="replace").strip()
            raise RuntimeError(f"ffmpeg saiu com código {rc}: {err[-300:]}")
    finally:
        if pump and not pump.done():
            pump.cancel()
            try:
                await pump
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        await _kill(ytdlp)
        await _kill(ffmpeg)
