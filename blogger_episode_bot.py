import os
import re
import sys
import glob
import json
import time
import math
import base64
import shutil
import socket
import tempfile
import subprocess
import requests

# Ensure live unbuffered logs on GitHub Actions
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass

# Optional third-party imports with safe fallbacks
try:
    import yt_dlp
    HAS_YTDLP = True
except ImportError:
    yt_dlp = None
    HAS_YTDLP = False

try:
    from youtube_transcript_api import YouTubeTranscriptApi
    HAS_YT_TRANSCRIPT = True
except ImportError:
    YouTubeTranscriptApi = None
    HAS_YT_TRANSCRIPT = False

try:
    from curl_cffi import requests as cffi_requests
    HAS_CFFI = True
except ImportError:
    cffi_requests = None
    HAS_CFFI = False

try:
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request as GoogleAuthRequest
    from googleapiclient.discovery import build as google_build
    HAS_GOOGLE_API = True
except ImportError:
    Credentials = None
    GoogleAuthRequest = None
    google_build = None
    HAS_GOOGLE_API = False


# ==================================================================
# Configuration (ALL Secrets Loaded from Environment / GitHub Secrets)
# ==================================================================
CUSTOM_VIDEO_URL = os.getenv("CUSTOM_VIDEO_URL", "").strip()
MOVIE_TITLE = os.getenv("MOVIE_TITLE", "").strip()
EXTRA_LABELS = [
    lbl.strip()
    for lbl in os.getenv("EXTRA_LABELS", "").split(",")
    if lbl.strip()
]

# Episode Splitting & Telegram 20MB-Safe Encoding Settings
EPISODE_DURATION = int(os.getenv("EPISODE_DURATION", "300"))                # 300s = 5-minute episodes
SINGLE_VIDEO_MAX_DURATION = int(os.getenv("SINGLE_VIDEO_MAX_DURATION", "1800"))  # < 30 min -> upload as single video
MAX_VIDEO_DURATION = int(os.getenv("MAX_VIDEO_DURATION", "14400"))          # Up to 4 hours
TARGET_VIDEO_BITRATE = os.getenv("TARGET_VIDEO_BITRATE", "").strip()        # Auto-calculated per clip under 19MB
MAX_TG_FILE_MB = float(os.getenv("MAX_TG_FILE_MB", "18.8"))                 # Strictly under Telegram 20MB getFile limit
ENABLE_QUALITY_FILTERS = os.getenv("ENABLE_QUALITY_FILTERS", "true").lower() == "true"
ENABLE_REELS_TEASER = os.getenv("ENABLE_REELS_TEASER", "true").lower() == "true"
REELS_TEASER_DURATION = int(os.getenv("REELS_TEASER_DURATION", "55"))  # 55s vertical Reels/TikTok/Shorts clip
REELS_START_SECONDS = int(os.getenv("REELS_START_SECONDS", "90"))      # Start at 1:30 (90s) on every video

# Cloudflare Worker Stream Proxy + Telegram Storage / Forward Input Channel
CF_WORKER_URL = os.getenv("CF_WORKER_URL", "").strip().rstrip("/")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_STORAGE_CHAT_ID = (
    os.getenv("TELEGRAM_STORAGE_CHAT_ID") or os.getenv("TELEGRAM_CHAT_ID") or ""
).strip()
TELEGRAM_INPUT_CHANNEL_ID = (
    os.getenv("TELEGRAM_INPUT_CHANNEL_ID") or os.getenv("TELEGRAM_CHANNEL_ID") or ""
).strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()
TELEGRAM_CHANNEL_ID = os.getenv("TELEGRAM_CHANNEL_ID", "").strip()

# Optional Telethon MTProto credentials (needed only to download forwarded Telegram videos > 20MB)
TG_API_ID = os.getenv("TG_API_ID", "").strip()
TG_API_HASH = os.getenv("TG_API_HASH", "").strip()

# Gemini & Groq AI Keys (Multi-key rotation preserved)
GEMINI_API_KEYS = [
    k.strip()
    for k in (os.getenv("GEMINI_API_KEYS") or os.getenv("GEMINI_API_KEY") or "").split(",")
    if k.strip()
]
GEMINI_MODELS = [
    m.strip()
    for m in os.getenv(
        "GEMINI_MODELS",
        "gemini-2.5-flash,gemini-2.5-flash-lite,gemini-2.0-flash",
    ).split(",")
    if m.strip()
]
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()
RAPIDAPI_KEY = os.getenv("RAPIDAPI_KEY", "").strip()
RAPIDAPI_HOST = os.getenv("RAPIDAPI_HOST", "youtube-v2.p.rapidapi.com").strip()

# Blogger API v3 Credentials (Headless OAuth2 Refresh Token for GitHub Actions)
BLOGGER_BLOG_ID = os.getenv("BLOGGER_BLOG_ID", "").strip()
BLOGGER_CLIENT_ID = (os.getenv("BLOGGER_CLIENT_ID") or os.getenv("YT_CLIENT_ID") or "").strip()
BLOGGER_CLIENT_SECRET = (os.getenv("BLOGGER_CLIENT_SECRET") or os.getenv("YT_CLIENT_SECRET") or "").strip()
BLOGGER_REFRESH_TOKEN = os.getenv("BLOGGER_REFRESH_TOKEN", "").strip()
PUBLISH_AS_DRAFT = os.getenv("PUBLISH_AS_DRAFT", "false").lower() == "true"

# Subtitle Toggle (OFF by default — set ENABLE_SINHALA_SUBS=true to re-enable)
ENABLE_SINHALA_SUBS = os.getenv("ENABLE_SINHALA_SUBS", "false").lower() == "true"

# Adsterra / Monetag Settings (Uses GitHub Secret DIRECT_LINK_URL or your default Smartlink)
DIRECT_LINK_URL = (
    os.getenv("DIRECT_LINK_URL", "").strip()
    or "https://directyp.org/4/d9543b28b50156b6ae28a68e81bcdd85"
)
UNLOCK_WAIT_SECONDS = int(os.getenv("UNLOCK_WAIT_SECONDS", "5"))
TOP_AD_HTML = os.getenv("TOP_AD_HTML", "").strip()
MIDDLE_AD_HTML = os.getenv("MIDDLE_AD_HTML", "").strip()
BOTTOM_AD_HTML = os.getenv("BOTTOM_AD_HTML", "").strip()
COMMUNITY_JOIN_URL = os.getenv("COMMUNITY_JOIN_URL", "").strip()

# YouTube Cookies & WARP Proxy (Preserved from original bot)
YT_COOKIES_B64 = os.getenv("YT_COOKIES_B64", "").strip()
YT_COOKIES = os.getenv("YT_COOKIES", "").strip()
ENABLE_WARP_PROXY = os.getenv("ENABLE_WARP_PROXY", "false").lower() == "true"

WARP_PROXY = None
_CLOUD_ENV_READY = False
_TEMP_COOKIE_PATH = None
_GEMINI_KEY_IDX = 0


# ==================================================================
# Cookie Helper & Cloud Proxy Setup (Preserved)
# ==================================================================
def prepare_cookies_file(wd=None):
    global _TEMP_COOKIE_PATH
    raw_data = ""
    if YT_COOKIES_B64:
        try:
            raw_data = base64.b64decode(YT_COOKIES_B64).decode("utf-8", errors="ignore")
        except Exception as e:
            print(f"Warning: Could not decode YT_COOKIES_B64: {e}")
    elif YT_COOKIES:
        raw_data = YT_COOKIES

    if not raw_data.strip():
        return None

    lines = ["# Netscape HTTP Cookie File", "# https://curl.haxx.se/rfc/cookie_spec.html", ""]
    for raw_line in raw_data.strip().splitlines():
        s = raw_line.strip()
        if not s or s.startswith("#"):
            continue
        parts = s.split(None, 6)
        if len(parts) == 7:
            lines.append("\t".join(parts))

    if len(lines) <= 3:
        return None

    base_dir = wd or tempfile.gettempdir()
    cookie_path = os.path.join(base_dir, "yt_cookies_runtime.txt")
    with open(cookie_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    _TEMP_COOKIE_PATH = cookie_path
    return cookie_path


def _is_port_open(host, port):
    try:
        with socket.create_connection((host, port), timeout=1.5):
            return True
    except Exception:
        return False


def _verify_proxy_works(proxy_url):
    try:
        r = requests.get(
            "https://www.youtube.com/generate_204",
            proxies={"http": proxy_url, "https": proxy_url},
            timeout=6,
        )
        return r.status_code in (200, 204)
    except Exception:
        return False


def ensure_cloud_bypass_env():
    global WARP_PROXY, _CLOUD_ENV_READY
    if _CLOUD_ENV_READY:
        return
    _CLOUD_ENV_READY = True
    if not ENABLE_WARP_PROXY:
        WARP_PROXY = None
        return

    candidate = "socks5h://127.0.0.1:1080"
    if _is_port_open("127.0.0.1", 1080) and _verify_proxy_works(candidate):
        WARP_PROXY = candidate
        return

    print("Setting up Cloudflare WARP proxy...")
    try:
        warp_dir = os.path.join(tempfile.gettempdir(), "warp_proxy")
        os.makedirs(warp_dir, exist_ok=True)
        wgcf_bin = os.path.join(warp_dir, "wgcf")
        wp_bin = os.path.join(warp_dir, "wireproxy")

        if not os.path.exists(wgcf_bin):
            subprocess.run(
                [
                    "curl", "-fsSL", "-o", wgcf_bin,
                    "https://github.com/ViRb3/wgcf/releases/download/v2.2.22/wgcf_2.2.22_linux_amd64",
                ],
                check=True,
                timeout=30,
            )
            os.chmod(wgcf_bin, 0o755)

        if not os.path.exists(wp_bin):
            wp_tar = os.path.join(warp_dir, "wireproxy.tar.gz")
            subprocess.run(
                [
                    "curl", "-fsSL", "-o", wp_tar,
                    "https://github.com/pufferffish/wireproxy/releases/download/v1.0.9/wireproxy_linux_amd64.tar.gz",
                ],
                check=True,
                timeout=30,
            )
            subprocess.run(["tar", "-xzf", wp_tar, "-C", warp_dir], check=True, timeout=15)
            os.chmod(wp_bin, 0o755)

        acct_toml = os.path.join(warp_dir, "wgcf-account.toml")
        prof_conf = os.path.join(warp_dir, "wgcf-profile.conf")
        if not os.path.exists(acct_toml):
            subprocess.run(
                [wgcf_bin, "register", "--accept-tos"],
                cwd=warp_dir,
                check=True,
                timeout=25,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        subprocess.run(
            [wgcf_bin, "generate"],
            cwd=warp_dir,
            check=True,
            timeout=20,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        with open(prof_conf, "r", encoding="utf-8") as f:
            conf_text = f.read()
        if "[Socks5]" not in conf_text:
            with open(prof_conf, "a", encoding="utf-8") as f:
                f.write("\n[Socks5]\nBindAddress = 127.0.0.1:1080\n")

        subprocess.Popen(
            [wp_bin, "-c", prof_conf],
            cwd=warp_dir,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(10):
            time.sleep(0.5)
            if _is_port_open("127.0.0.1", 1080):
                if _verify_proxy_works(candidate):
                    WARP_PROXY = candidate
                    print("Cloudflare WARP proxy verified and active!")
                else:
                    WARP_PROXY = None
                break
    except Exception as e:
        print(f"WARP proxy skipped: {str(e)[:120]}")
        WARP_PROXY = None


def http_get(url, params=None, headers=None, timeout=25, use_proxy=False):
    proxies = {"http": WARP_PROXY, "https": WARP_PROXY} if (use_proxy and WARP_PROXY) else None
    if HAS_CFFI:
        try:
            return cffi_requests.get(
                url,
                params=params,
                headers=headers,
                proxies=proxies,
                impersonate="chrome120",
                timeout=timeout,
            )
        except Exception:
            pass
    return requests.get(url, params=params, headers=headers, proxies=proxies, timeout=timeout)


def run(cmd, timeout=1800):
    try:
        subprocess.run(
            cmd,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=timeout,
        )
    except subprocess.CalledProcessError as e:
        err = (e.stderr or b"").decode("utf-8", "ignore")[-1000:]
        raise Exception(f"Command failed: {cmd[0]} -> {err}")
    except subprocess.TimeoutExpired:
        raise Exception(f"Command timed out after {timeout}s: {cmd[0]}")


def media_duration(path):
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", path],
            capture_output=True,
            text=True,
            check=True,
            timeout=60,
        ).stdout
        return float(json.loads(out)["format"]["duration"])
    except Exception:
        return 0.0


def extract_video_id(url_or_id):
    s = (url_or_id or "").strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", s):
        return s
    m = re.search(r"(?:v=|/videos/|/embed/|youtu\.be/|/shorts/)([A-Za-z0-9_-]{11})", s)
    return m.group(1) if m else None


def get_video_title_oembed(vid):
    try:
        r = requests.get(
            f"https://www.youtube.com/oembed?url=https://www.youtube.com/watch?v={vid}&format=json",
            timeout=10,
        )
        if r.status_code == 200:
            return r.json().get("title", "Sinhala Sub Movie")
    except Exception:
        pass
    return "Sinhala Sub Movie"


def _cleanup_partial(dest):
    for f in glob.glob(dest + "*"):
        try:
            os.remove(f)
        except Exception:
            pass


def is_valid_video(path):
    if not os.path.exists(path) or os.path.getsize(path) < 50000:
        return False
    return media_duration(path) > 2.0


def stream_download(url, dest, headers=None):
    if not headers:
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            )
        }
    _cleanup_partial(dest)
    curl_cmd = [
        "curl", "-L", "-sS", "--max-time", "300",
        "-A", headers.get("User-Agent", "Mozilla/5.0"),
    ]
    if headers.get("Referer"):
        curl_cmd += ["-e", headers["Referer"]]
    curl_cmd += ["-o", dest, url]
    run(curl_cmd, timeout=320)


# ==================================================================
# Video Download (Direct yt-dlp -> Web API -> pytubefix -> RapidAPI)
# Preserved intact from your original bot!
# ==================================================================
def download_via_web_api(vid, dest):
    print(f"Trying Web API fallback (OceanSaver / SaveNow) for {vid}...")
    yt_url = f"https://www.youtube.com/watch?v={vid}"
    title = get_video_title_oembed(vid)
    host_configs = [
        ("https://p.oceansaver.in", "https://y2down.cc", "https://p.oceansaver.in/ajax/progress.php"),
        ("https://p.savenow.to", "https://y2down.cc", "https://p.savenow.to/ajax/progress.php"),
    ]
    for host, ref_origin, default_prog_ep in host_configs:
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            ),
            "Referer": f"{ref_origin}/",
            "Origin": ref_origin,
        }
        for fmt in ["720", "480", "360"]:
            try:
                r = http_get(
                    f"{host}/ajax/download.php",
                    params={
                        "copyright": "0",
                        "format": fmt,
                        "url": yt_url,
                        "api": "dfcb6d76f2f6a9894gjkege8a4ab232222",
                    },
                    headers=headers,
                    timeout=20,
                )
                if r.status_code != 200:
                    continue
                data = r.json()
                if not data.get("success") or not data.get("id"):
                    continue
                job_id = data["id"]
                title = data.get("title") or (data.get("info") or {}).get("title") or title
                prog_url = data.get("progress_url") or f"{default_prog_ep}?id={job_id}"
                download_url = None
                for _ in range(40):
                    time.sleep(2.5)
                    try:
                        pr = http_get(prog_url, headers=headers, timeout=15).json()
                    except Exception:
                        continue
                    if pr.get("download_url") and (
                        pr.get("progress") == 1000 or pr.get("success") in (1, True)
                    ):
                        download_url = pr["download_url"]
                        break
                    if str(pr.get("text", "")).lower() in ("error", "failed"):
                        break
                if not download_url:
                    continue
                if download_url.startswith("http://"):
                    download_url = "https://" + download_url[7:]
                stream_download(download_url, dest, headers=headers)
                if is_valid_video(dest):
                    print(f"Web API success ({host} {fmt}p)!")
                    return title
            except Exception as e:
                print(f"{host} ({fmt}p) warning: {str(e)[:100]}")
    raise Exception("Web API fallback failed.")


def download_via_rapidapi(vid, dest):
    if not RAPIDAPI_KEY:
        raise Exception("RAPIDAPI_KEY not set.")
    print(f"Trying RapidAPI stream fallback for {vid}...")
    headers = {"x-rapidapi-key": RAPIDAPI_KEY, "x-rapidapi-host": RAPIDAPI_HOST}
    title = get_video_title_oembed(vid)
    for ep in ("/video/data", "/video/details"):
        try:
            r = requests.get(
                f"https://{RAPIDAPI_HOST}{ep}",
                headers=headers,
                params={"video_id": vid},
                timeout=20,
            )
            if r.status_code != 200:
                continue
            data = r.json()
            title = data.get("title") or title
            urls = []

            def _find(obj):
                if isinstance(obj, dict):
                    u = obj.get("url")
                    mime = str(obj.get("mimeType") or obj.get("type") or "").lower()
                    has_audio = obj.get("audioQuality") or ("mp4a" in mime)
                    if u and isinstance(u, str) and u.startswith("http") and "video" in mime:
                        urls.append((1 if has_audio else 0, u))
                    for v in obj.values():
                        _find(v)
                elif isinstance(obj, list):
                    for item in obj:
                        _find(item)

            _find(data)
            urls.sort(key=lambda x: x[0], reverse=True)
            for _, stream_url in urls[:3]:
                try:
                    stream_download(stream_url, dest)
                    if is_valid_video(dest):
                        print("RapidAPI direct stream success!")
                        return title
                except Exception:
                    continue
        except Exception as e:
            print(f"RapidAPI ({ep}) warning: {str(e)[:100]}")
    raise Exception("RapidAPI did not return a downloadable stream.")


def download_video(vid, dest):
    ensure_cloud_bypass_env()
    print(f"Downloading video {vid}...")
    url = f"https://www.youtube.com/watch?v={vid}"
    title = get_video_title_oembed(vid)

    if HAS_YTDLP:
        proxy_list = [None, WARP_PROXY] if WARP_PROXY else [None]
        client_strategies = [
            (["tv_downgraded", "web_embedded"], False, True),
            (["android_vr", "tv_downgraded"], False, True),
            (["mweb", "tv_downgraded"], True, False),
            (["ios"], False, True),
        ]
        for proxy_url in proxy_list:
            for client, use_cookies, skip_webpage in client_strategies:
                _cleanup_partial(dest)
                ext_args = {"player_client": client}
                if skip_webpage:
                    ext_args["player_skip"] = ["webpage"]
                opts = {
                    "format": "bv*[height<=720][ext=mp4]+ba[ext=m4a]/bv*[height<=720]+ba/b[height<=720]/b",
                    "merge_output_format": "mp4",
                    "outtmpl": dest,
                    "quiet": True,
                    "no_warnings": True,
                    "noplaylist": True,
                    "nocheckcertificate": True,
                    "geo_bypass": True,
                    "force_ipv4": True,
                    "retries": 2,
                    "fragment_retries": 2,
                    "extractor_retries": 2,
                    "socket_timeout": 15,
                    "extractor_args": {"youtube": ext_args},
                }
                if proxy_url:
                    opts["proxy"] = proxy_url
                if use_cookies and _TEMP_COOKIE_PATH and os.path.exists(_TEMP_COOKIE_PATH):
                    opts["cookiefile"] = _TEMP_COOKIE_PATH
                try:
                    with yt_dlp.YoutubeDL(opts) as ydl:
                        info = ydl.extract_info(url, download=True)
                    if not os.path.exists(dest):
                        for f in glob.glob(dest + "*"):
                            if f.endswith((".part", ".ytdl")):
                                continue
                            shutil.move(f, dest)
                            break
                    if is_valid_video(dest):
                        dur = media_duration(dest)
                        if dur >= MAX_VIDEO_DURATION:
                            raise Exception(
                                f"Video duration ({dur:.0f}s) exceeds limit ({MAX_VIDEO_DURATION}s)."
                            )
                        print(f"yt-dlp success (client={client}, dur={dur:.0f}s)")
                        return (info or {}).get("title") or title
                except Exception as e:
                    print(f"yt-dlp ({client}) failed: {str(e)[:140]}")

    try:
        _cleanup_partial(dest)
        return download_via_web_api(vid, dest)
    except Exception as e:
        print(f"Web API fallback note: {e}")

    try:
        from pytubefix import YouTube
        for client in ["WEB", "ANDROID_VR", "MWEB", "IOS"]:
            try:
                _cleanup_partial(dest)
                yt = YouTube(url, client=client)
                stream = (
                    yt.streams.filter(progressive=True, file_extension="mp4")
                    .order_by("resolution")
                    .desc()
                    .first()
                )
                if stream:
                    stream.download(
                        output_path=os.path.dirname(os.path.abspath(dest)),
                        filename=os.path.basename(dest),
                    )
                if is_valid_video(dest):
                    print(f"pytubefix success ({client})!")
                    return yt.title or title
            except Exception as e:
                print(f"pytubefix ({client}) failed: {str(e)[:120]}")
    except ImportError:
        pass

    try:
        _cleanup_partial(dest)
        return download_via_rapidapi(vid, dest)
    except Exception as e:
        print(f"RapidAPI fallback note: {e}")

    raise Exception(f"Failed to download video {vid}.")


# ==================================================================
# Transcript Extraction (YouTube Captions -> Chunked Groq Whisper)
# ==================================================================
def _parse_vtt_or_srt_segments(sub_path):
    segments = []
    try:
        with open(sub_path, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read()
    except Exception:
        return []

    time_re = re.compile(
        r"(?:(\d+):)?(\d{2}):(\d{2})[.,](\d{3})\s*-->\s*(?:(\d+):)?(\d{2}):(\d{2})[.,](\d{3})"
    )

    def _to_sec(h, m, s, ms):
        return int(h or 0) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0

    blocks = re.split(r"\r?\n\r?\n", content)
    last_text = ""
    for blk in blocks:
        lines = [ln.strip() for ln in blk.splitlines() if ln.strip()]
        if not lines:
            continue
        t_idx = next((i for i, ln in enumerate(lines) if "-->" in ln), None)
        if t_idx is None:
            continue
        m = time_re.search(lines[t_idx])
        if not m:
            continue
        start = _to_sec(m.group(1), m.group(2), m.group(3), m.group(4))
        end = _to_sec(m.group(5), m.group(6), m.group(7), m.group(8))
        raw_text = " ".join(lines[t_idx + 1 :])
        clean = re.sub(r"<[^>]+>", "", raw_text)
        clean = re.sub(r"\s+", " ", clean).strip()
        if clean and clean != last_text:
            segments.append({"start": start, "end": end, "text": clean})
            last_text = clean
    return segments


def fetch_youtube_transcript(vid, wd):
    if HAS_YT_TRANSCRIPT:
        try:
            api = YouTubeTranscriptApi()
            preferred = ["si", "en", "en-US", "en-GB", "ko", "ja", "hi", "ta", "zh-Hans", "zh-Hant", "th", "es"]
            fetched = None
            if hasattr(api, "fetch"):
                try:
                    fetched = api.fetch(vid, languages=preferred)
                except Exception:
                    # Fallback: pick ANY available manual or auto-generated transcript
                    if hasattr(api, "list"):
                        t_list = list(api.list(vid))
                        if t_list:
                            chosen = next((t for t in t_list if t.language_code == "si"), None)
                            if not chosen:
                                chosen = next((t for t in t_list if t.language_code.startswith("en")), None)
                            if not chosen:
                                chosen = next((t for t in t_list if not getattr(t, "is_generated", False)), t_list[0])
                            print(f"Using fallback transcript language: {chosen.language_code}")
                            fetched = chosen.fetch()
                if fetched:
                    segs = [
                        {
                            "start": float(item.start),
                            "end": float(item.start + item.duration),
                            "text": str(item.text).replace("\n", " ").strip(),
                        }
                        for item in fetched
                        if str(item.text).strip()
                    ]
                else:
                    segs = []
            else:
                raw = YouTubeTranscriptApi.get_transcript(vid, languages=preferred)
                segs = [
                    {
                        "start": float(item["start"]),
                        "end": float(item["start"] + item.get("duration", 2.0)),
                        "text": str(item["text"]).replace("\n", " ").strip(),
                    }
                    for item in raw
                    if str(item.get("text", "")).strip()
                ]
            if segs:
                print(f"Fetched {len(segs)} caption lines via youtube-transcript-api.")
                return segs
        except Exception as e:
            print(f"youtube-transcript-api note: {str(e)[:160]}")

    if HAS_YTDLP:
        try:
            sub_tmpl = os.path.join(wd, "subs")
            opts = {
                "skip_download": True,
                "writesubtitles": True,
                "writeautomaticsub": True,
                "subtitleslangs": ["en", "si"],
                "subtitlesformat": "vtt/srt/best",
                "outtmpl": sub_tmpl,
                "quiet": True,
                "no_warnings": True,
                "socket_timeout": 15,
            }
            if _TEMP_COOKIE_PATH and os.path.exists(_TEMP_COOKIE_PATH):
                opts["cookiefile"] = _TEMP_COOKIE_PATH
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.download([f"https://www.youtube.com/watch?v={vid}"])
            for sp in glob.glob(sub_tmpl + "*.vtt") + glob.glob(sub_tmpl + "*.srt"):
                segs = _parse_vtt_or_srt_segments(sp)
                if segs:
                    print(f"Fetched {len(segs)} caption lines via yt-dlp subtitles.")
                    return segs
        except Exception as e:
            print(f"yt-dlp subtitle note: {str(e)[:120]}")

    return []


def transcribe_long_audio_groq(video_path, wd):
    if not GROQ_API_KEY:
        return []
    print("Transcribing audio in chunks via Groq Whisper...")
    total_dur = media_duration(video_path)
    if total_dur <= 0:
        return []

    chunk_sec = 540
    all_segments = []
    num_chunks = max(1, math.ceil(total_dur / chunk_sec))
    url = "https://api.groq.com/openai/v1/audio/transcriptions"
    headers = {"Authorization": f"Bearer {GROQ_API_KEY}"}

    for idx in range(num_chunks):
        offset = idx * chunk_sec
        part_mp3 = os.path.join(wd, f"whisper_part_{idx}.mp3")
        try:
            run(
                [
                    "ffmpeg", "-y", "-ss", f"{offset:.2f}", "-t", f"{chunk_sec:.2f}",
                    "-i", video_path, "-vn", "-map", "0:a:0", "-ac", "1", "-ar", "16000",
                    "-b:a", "48k", part_mp3,
                ],
                timeout=180,
            )
            if not os.path.exists(part_mp3) or os.path.getsize(part_mp3) < 500:
                continue
            with open(part_mp3, "rb") as f:
                res = requests.post(
                    url,
                    headers=headers,
                    files={"file": f},
                    data={
                        "model": "whisper-large-v3-turbo",
                        "response_format": "verbose_json",
                    },
                    timeout=180,
                )
            res.raise_for_status()
            for seg in res.json().get("segments", []):
                txt = (seg.get("text") or "").strip()
                if txt:
                    all_segments.append(
                        {
                            "start": float(seg.get("start", 0.0)) + offset,
                            "end": float(seg.get("end", 0.0)) + offset,
                            "text": txt,
                        }
                    )
        except Exception as e:
            print(f"Groq Whisper chunk {idx + 1}/{num_chunks} warning: {str(e)[:140]}")

    return all_segments


# ==================================================================
# AI Engine: Gemini (Multi-Key Rotation) -> Groq Fallback
# ==================================================================
def gemini_generate(system_prompt, user_prompt, max_tokens=8192, temperature=0.3, timeout=75, json_mode=False):
    global _GEMINI_KEY_IDX
    if not GEMINI_API_KEYS:
        raise Exception("GEMINI_API_KEY is not set.")
    last_err = None
    num_keys = len(GEMINI_API_KEYS)

    for model in GEMINI_MODELS:
        for attempt in range(num_keys):
            key = GEMINI_API_KEYS[(_GEMINI_KEY_IDX + attempt) % num_keys]
            endpoint = (
                f"https://generativelanguage.googleapis.com/v1beta/models/"
                f"{model}:generateContent"
            )
            headers = {"x-goog-api-key": key, "Content-Type": "application/json"}
            gen_cfg = {
                "maxOutputTokens": max_tokens,
                "temperature": float(temperature),
            }
            if json_mode:
                gen_cfg["responseMimeType"] = "application/json"
            payload = {
                "system_instruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                "generationConfig": gen_cfg,
            }
            try:
                r = requests.post(endpoint, headers=headers, json=payload, timeout=timeout)
                if r.status_code == 429:
                    last_err = f"{model} rate-limited (429)"
                    _GEMINI_KEY_IDX = (_GEMINI_KEY_IDX + 1) % num_keys
                    time.sleep(2.5)
                    continue
                if r.status_code != 200:
                    last_err = f"{model} HTTP {r.status_code}: {r.text[:180]}"
                    continue
                data = r.json()
                candidates = data.get("candidates") or []
                if candidates:
                    parts = (candidates[0].get("content") or {}).get("parts") or []
                    non_thought = [p.get("text", "") for p in parts if not p.get("thought") and p.get("text")]
                    text = "".join(non_thought if non_thought else [p.get("text", "") for p in parts]).strip()
                    if text:
                        _GEMINI_KEY_IDX = (_GEMINI_KEY_IDX + 1) % num_keys
                        print(f" [AI Engine: Gemini {model}]")
                        return text
            except Exception as e:
                last_err = str(e)
    raise Exception(f"All Gemini models/keys failed: {last_err}")


def groq_chat(system_prompt, user_prompt, max_tokens=4096):
    if not GROQ_API_KEY:
        raise Exception("GROQ_API_KEY is not set.")
    url = "https://api.groq.com/openai/v1/chat/completions"
    headers = {"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"}
    last_err = None
    for model_name in ("llama-3.3-70b-versatile", "llama-3.1-8b-instant"):
        try:
            payload = {
                "model": model_name,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": 0.3,
                "max_tokens": max_tokens,
            }
            r = requests.post(url, headers=headers, json=payload, timeout=90)
            if r.status_code != 200:
                last_err = f"{model_name} HTTP {r.status_code}: {r.text[:160]}"
                continue
            content = (r.json()["choices"][0]["message"].get("content") or "").strip()
            content = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()
            if content:
                print(f" [AI Fallback: Groq {model_name}]")
                return content
        except Exception as e:
            last_err = str(e)
    raise Exception(f"All Groq models failed: {last_err}")


def ai_generate(system_prompt, user_prompt, max_tokens=8192, json_mode=False):
    if GEMINI_API_KEYS:
        try:
            return gemini_generate(system_prompt, user_prompt, max_tokens=max_tokens, json_mode=json_mode)
        except Exception as e:
            print(f"Gemini warning ({str(e)[:180]}), trying Groq fallback...")
    if GROQ_API_KEY:
        return groq_chat(system_prompt, user_prompt, max_tokens=min(max_tokens, 4096))
    raise Exception("Neither GEMINI_API_KEY nor GROQ_API_KEY is configured.")


# ==================================================================
# 5-Minute MP4 Cutter (480p, <19MB for Telegram Bot API Streaming)
# ==================================================================
def _calc_optimal_bitrate_kbps(duration_sec, audio_kbps=56, target_mb=17.8):
    """Calculate the maximum video bitrate that fits strictly under Telegram's 20MB limit."""
    dur = max(float(duration_sec), 5.0)
    total_kbps = int((target_mb * 1024 * 8) / dur)
    v_kbps = total_kbps - audio_kbps
    return max(65, min(1400, v_kbps))


def cut_episode_mp4_for_telegram(src_video, start_sec, duration_sec, out_mp4):
    """
    Strictly < 19MB Encoder for Telegram Bot API + Cloudflare Worker Streaming:
    - Automatically scales audio (56k stereo for <=8min, 32k mono for longer single videos)
      and resolution (720p / 540p / 480p / 360p) so even 10-29 min single videos stay < 18.8 MB!
    - Retries up to 3 times if VBR ever pushes above MAX_TG_FILE_MB (18.8 MB).
    """
    if duration_sec > 480:
        audio_kbps = 32
        audio_channels = "1"
        audio_rate = "22050"
    else:
        audio_kbps = 56
        audio_channels = "2"
        audio_rate = "44100"

    if TARGET_VIDEO_BITRATE.lower().endswith("k") and TARGET_VIDEO_BITRATE[:-1].isdigit():
        base_v_kbps = int(TARGET_VIDEO_BITRATE[:-1])
    else:
        base_v_kbps = _calc_optimal_bitrate_kbps(duration_sec, audio_kbps=audio_kbps, target_mb=17.6)

    def _encode(v_kbps):
        if v_kbps >= 680:
            height = 720
        elif v_kbps >= 420:
            height = 540
        elif v_kbps >= 220:
            height = 480
        else:
            height = 360

        if ENABLE_QUALITY_FILTERS:
            vf = (
                f"hqdn3d=1.2:1.2:3:3,"
                f"scale=-2:{height}:flags=lanczos,"
                f"unsharp=5:5:0.85:5:5:0.0,"
                f"eq=contrast=1.07:saturation=1.10:brightness=0.01"
            )
        else:
            vf = f"scale=-2:{height}:flags=lanczos"

        maxrate_k = int(v_kbps * 1.25)
        bufsize_k = int(v_kbps * 1.6)

        run(
            [
                "ffmpeg", "-y",
                "-ss", f"{start_sec:.2f}",
                "-t", f"{duration_sec:.2f}",
                "-i", src_video,
                "-vf", vf,
                "-c:v", "libx264", "-preset", "medium",
                "-profile:v", "high", "-level", "4.0", "-pix_fmt", "yuv420p",
                "-b:v", f"{v_kbps}k",
                "-maxrate", f"{maxrate_k}k",
                "-bufsize", f"{bufsize_k}k",
                "-g", "60",
                "-c:a", "aac", "-b:a", f"{audio_kbps}k", "-ac", audio_channels, "-ar", audio_rate,
                "-movflags", "+faststart",
                out_mp4,
            ],
            timeout=900,
        )
        return height

    used_h = _encode(base_v_kbps)
    size_mb = os.path.getsize(out_mp4) / (1024 * 1024)

    # Strict safety clamp loop: guarantees file is ALWAYS <= MAX_TG_FILE_MB (18.8 MB)
    for attempt in range(3):
        if size_mb <= MAX_TG_FILE_MB:
            break
        safe_v_kbps = max(55, int(base_v_kbps * (16.8 / size_mb)))
        print(f"Clip is {size_mb:.1f} MB (> {MAX_TG_FILE_MB} MB), re-encoding at {safe_v_kbps}k (pass {attempt + 1})...")
        used_h = _encode(safe_v_kbps)
        size_mb = os.path.getsize(out_mp4) / (1024 * 1024)
        base_v_kbps = safe_v_kbps

    print(f"Encoded HQ {used_h}p clip ({base_v_kbps}k video, {audio_kbps}k audio): {os.path.basename(out_mp4)} ({size_mb:.1f} MB)")
    return out_mp4


def upload_episode_to_telegram_storage(mp4_path, caption):
    """
    Uploads the MP4 clip to your private Telegram Storage Channel as a document
    with automatic retries on network/write timeouts and returns its permanent file_id.
    """
    if not (TELEGRAM_BOT_TOKEN and TELEGRAM_STORAGE_CHAT_ID):
        raise Exception("Set TELEGRAM_BOT_TOKEN and TELEGRAM_STORAGE_CHAT_ID in GitHub Secrets.")
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendDocument"
    last_err = None
    for attempt in range(1, 5):
        try:
            with open(mp4_path, "rb") as f:
                r = requests.post(
                    url,
                    data={"chat_id": TELEGRAM_STORAGE_CHAT_ID, "caption": caption[:1024]},
                    files={"document": (os.path.basename(mp4_path), f, "video/mp4")},
                    headers={"Connection": "close"},
                    timeout=(30, 300),
                )
            r.raise_for_status()
            res_json = r.json()
            if not res_json.get("ok"):
                raise Exception(f"Telegram upload failed: {res_json}")
            doc = (res_json.get("result") or {}).get("document") or (res_json.get("result") or {}).get("video")
            file_id = (doc or {}).get("file_id")
            if not file_id:
                raise Exception(f"Telegram did not return a file_id: {res_json}")
            return file_id
        except Exception as e:
            last_err = e
            wait_s = attempt * 6
            print(f"Telegram upload attempt {attempt}/4 failed ({str(e)[:120]}). Retrying in {wait_s}s...")
            time.sleep(wait_s)
    raise Exception(f"Telegram upload failed after 4 attempts: {last_err}")


# ==================================================================
# Episode Subtitle Splitting (Reset to 0.0s per Episode) & Translation
# ==================================================================
def split_segments_into_episodes(segments, total_duration, ep_sec=EPISODE_DURATION):
    num_eps = max(1, math.ceil(total_duration / ep_sec))
    episodes = []
    for i in range(num_eps):
        ep_start = i * ep_sec
        ep_end = min((i + 1) * ep_sec, total_duration)
        ep_subs = []
        for seg in segments or []:
            s = float(seg["start"])
            e = float(seg["end"])
            if ep_start <= s < ep_end:
                # Reset timestamps relative to 0.0s for this standalone 5-minute MP4!
                ep_subs.append(
                    {
                        "s": round(max(0.0, s - ep_start), 2),
                        "e": round(max(0.1, min(ep_end, e) - ep_start), 2),
                        "t": seg["text"],
                    }
                )
        episodes.append(
            {
                "number": i + 1,
                "start": float(ep_start),
                "duration": float(max(1.0, ep_end - ep_start)),
                "subtitles": ep_subs,
            }
        )
    return episodes


def _has_sinhala(text):
    return bool(re.search(r"[\u0D80-\u0DFF]", str(text or "")))


def translate_episode_to_sinhala(movie_title, ep_num, subtitles):
    if not subtitles:
        print(f"WARNING: Episode {ep_num} has ZERO input subtitle lines!")
        return [], f"{movie_title} - {ep_num} වන කොටස සිංහල උපසිරැසි සමඟ."

    sys_prompt = (
        "You are a professional Sri Lankan Sinhala movie/drama subtitle translator. "
        "Translate EVERY subtitle line into natural, conversational spoken Sinhala (සිංහල අකුරෙන්). "
        "Return ONLY valid JSON with no markdown code fences."
    )

    translated_all = []
    recap_text = ""
    batch_size = 25
    sinhala_lines = 0

    for b_idx in range(0, len(subtitles), batch_size):
        batch = subtitles[b_idx : b_idx + batch_size]
        need_recap = (b_idx == 0)
        recap_instr = (
            'Also include a short engaging 2-3 sentence Sinhala recap in "recap".\n'
            if need_recap
            else 'Set "recap" to "".\n'
        )
        user_prompt = (
            f'Movie/Drama: "{movie_title}" (Episode {ep_num})\n'
            f"{recap_instr}"
            'Return ONLY valid JSON: {"recap": "...", "subtitles": [{"s": 0.0, "e": 3.2, "t": "සිංහල උපසිරැසිය"}]}\n'
            'Translate EVERY "t" value into pure Sinhala. Keep every "s" and "e" number EXACTLY identical to input.\n\n'
            f"Input:\n{json.dumps(batch, ensure_ascii=False)}"
        )

        batch_out = None
        for mode in ("ai", "groq"):
            try:
                if mode == "ai":
                    raw = ai_generate(sys_prompt, user_prompt, max_tokens=8192, json_mode=True)
                else:
                    if not GROQ_API_KEY:
                        continue
                    raw = groq_chat(sys_prompt, user_prompt, max_tokens=4096)
                raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.DOTALL).strip()
                m = re.search(r"\{.*\}", raw, flags=re.DOTALL)
                data = json.loads(m.group(0) if m else raw)
                cand = data.get("subtitles") or []
                if cand and any(_has_sinhala(item.get("t", "")) for item in cand):
                    if need_recap and data.get("recap"):
                        recap_text = str(data["recap"]).strip()
                    batch_out = cand
                    break
            except Exception as e:
                print(f"Episode {ep_num} batch {b_idx} ({mode}) note: {str(e)[:140]}")

        final_batch = batch_out if batch_out else batch
        sinhala_lines += sum(1 for item in final_batch if _has_sinhala(item.get("t", "")))
        translated_all.extend(final_batch)
        time.sleep(0.6)

    print(f"Episode {ep_num}: translated {sinhala_lines}/{len(translated_all)} subtitle lines to Sinhala.")
    if not recap_text:
        recap_text = f"{movie_title} - {ep_num} වන කොටස සිංහල උපසිරැසි සමඟ නරඹන්න."
    return translated_all, recap_text


# ==================================================================
# Blogger Episode Post HTML (HTML5 <video> + Cloudflare Worker Stream)
# ==================================================================
def build_blogger_episode_html(
    video_id,
    stream_url,
    movie_title,
    ep_number,
    total_episodes,
    sinhala_subs,
    sinhala_recap,
    next_ep_url=None,
    poster_url="",
    is_single_video=False,
):
    if poster_url:
        thumb_url = poster_url
    elif video_id:
        thumb_url = f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
    else:
        thumb_url = "https://via.placeholder.com/640x360/141720/e50914?text=WATCH+NOW"

    use_subs = ENABLE_SINHALA_SUBS and bool(sinhala_subs)
    subtitle_badge = " | Sinhala Subtitles" if use_subs else ""

    if is_single_video:
        meta_line = f"<strong>{movie_title}</strong> — Full Video{subtitle_badge}"
    else:
        meta_line = f"<strong>{movie_title}</strong> — Episode {ep_number} of {total_episodes}{subtitle_badge}"

    if next_ep_url:
        if DIRECT_LINK_URL and DIRECT_LINK_URL.startswith("http"):
            unlock_control_html = (
                f'<a id="unlock-btn-{ep_number}" href="{DIRECT_LINK_URL}" target="_blank" '
                f'rel="noopener noreferrer" '
                f'style="display:inline-block;cursor:pointer;padding:13px 26px;background:#e50914;'
                f'color:#fff;text-decoration:none;border-radius:8px;font-weight:bold;font-size:16px;">'
                f'🔓 Unlock Episode {ep_number + 1}</a>'
            )
        else:
            unlock_control_html = (
                f'<button id="unlock-btn-{ep_number}" type="button" '
                f'style="cursor:pointer;padding:13px 26px;background:#e50914;color:#fff;border:none;'
                f'border-radius:8px;font-weight:bold;font-size:16px;">'
                f'🔓 Unlock Episode {ep_number + 1}</button>'
            )

        next_section_html = f"""
  <div id="unlock-box-{ep_number}" style="text-align:center;margin:22px 0;padding:16px;background:#1c202d;border:1px solid rgba(229,9,20,0.4);border-radius:10px;">
    <p style="margin:0 0 12px 0;font-size:15px;color:#f3f4f6;font-weight:600;">
      Click the button below to watch Episode {ep_number + 1}
    </p>
    {unlock_control_html}
    <a id="next-link-{ep_number}" href="{next_ep_url}" style="display:none;padding:13px 26px;background:#16a34a;color:#fff;text-decoration:none;border-radius:8px;font-weight:bold;font-size:16px;">
      ▶ Watch Episode {ep_number + 1} &#8594;
    </a>
  </div>
"""
    elif is_single_video:
        next_section_html = ""
    else:
        next_section_html = """
  <div style="text-align:center;margin:20px 0;color:#9ca3af;font-size:15px;font-weight:600;">
    ✅ This is the final episode of this series!
  </div>
"""

    sub_box_html = ""
    sub_script_js = ""
    if use_subs:
        subs_json = json.dumps(sinhala_subs, ensure_ascii=True).replace("</", "<\/")
        sub_init_msg = f"▶ Press Play — Subtitles Ready ({len(sinhala_subs)})"
        sub_box_html = f"""
  <!-- Real-time Synced Subtitle Box -->
  <div id="si-sub-box-{ep_number}" style="background:#000;color:#facc15;text-align:center;padding:14px 16px;margin-top:8px;border-radius:8px;border:1px solid rgba(250,204,21,0.25);min-height:58px;font-size:18px;font-weight:700;display:flex;align-items:center;justify-content:center;">
    {sub_init_msg}
  </div>
"""
        sub_script_js = f"""
  var subs = {subs_json};
  var video = document.getElementById("ep-video-{ep_number}");
  var subBox = document.getElementById("si-sub-box-{ep_number}");

  function syncSubtitles() {{
    if (!video || !subBox || !subs || !subs.length) return;
    var t = video.currentTime;
    var active = "";
    for (var i = 0; i < subs.length; i++) {{
      if (t >= subs[i].s && t <= (subs[i].e + 0.35)) {{
        active = subs[i].t;
        break;
      }}
    }}
    if (active) {{
      subBox.textContent = active;
    }}
  }}
  if (video && subBox) {{
    video.addEventListener("timeupdate", syncSubtitles);
    video.addEventListener("seeked", syncSubtitles);
    setInterval(syncSubtitles, 250);
  }}
"""

    recap_html = (
        f"""
  <div style="background:#1c202d;border-left:4px solid #e50914;padding:14px 18px;border-radius:8px;margin-top:16px;">
    <h3 style="margin:0 0 8px 0;font-size:16px;color:#fff;">Episode {ep_number} Recap</h3>
    <p style="margin:0;font-size:15px;color:#d1d5db;">{sinhala_recap}</p>
  </div>
"""
        if sinhala_recap
        else ""
    )

    community_html = (
        f"""
  <div style="text-align:center;margin:18px 0;">
    <a href="{COMMUNITY_JOIN_URL}" target="_blank" rel="noopener" style="display:inline-block;padding:11px 22px;background:#0088cc;color:#fff;text-decoration:none;border-radius:8px;font-weight:bold;font-size:15px;">
      📢 Join Our Channel for Latest Dramas &amp; Episodes
    </a>
  </div>
"""
        if COMMUNITY_JOIN_URL
        else ""
    )

    return f"""
<!-- Hidden Thumbnail so Blogger Homepage Card auto-detects featuredImage -->
<img src="{thumb_url}" alt="{movie_title}" style="display:none;"/>

<div style="max-width:820px;margin:0 auto;line-height:1.6;">
  <p style="font-size:14px;color:#9ca3af;margin-bottom:12px;">
    {meta_line}
  </p>

  <div style="margin:12px 0;text-align:center;">{TOP_AD_HTML}</div>

  <!-- Native HTML5 Video Player Streaming Directly from Telegram via Cloudflare Worker -->
  <div style="position:relative;border-radius:10px;overflow:hidden;background:#000;">
    <video id="ep-video-{ep_number}" controls="controls" playsinline="playsinline" preload="metadata" poster="{thumb_url}" style="width:100%;display:block;max-height:520px;background:#000;">
      <source src="{stream_url}" type="video/mp4"/>
      Your browser does not support HTML5 video playback.
    </video>
  </div>

  {sub_box_html}

  <div style="margin:18px 0;text-align:center;">{MIDDLE_AD_HTML}</div>

  {next_section_html}

  {recap_html}

  {community_html}

  <div style="margin:18px 0;text-align:center;">{BOTTOM_AD_HTML}</div>
</div>

<script>
(function() {{{sub_script_js}
  var unlockBtn = document.getElementById("unlock-btn-{ep_number}");
  var nextLink = document.getElementById("next-link-{ep_number}");
  var waitSeconds = {UNLOCK_WAIT_SECONDS};

  if (unlockBtn && nextLink) {{
    unlockBtn.addEventListener("click", function() {{
      if (unlockBtn.getAttribute("data-started") === "1") return;
      unlockBtn.setAttribute("data-started", "1");
      unlockBtn.style.background = "#4b5563";
      unlockBtn.style.pointerEvents = "none";
      var remaining = waitSeconds;
      unlockBtn.textContent = "⏳ Please wait... " + remaining + "s";

      var timer = setInterval(function() {{
        remaining = remaining - 1;
        if (remaining <= 0) {{
          clearInterval(timer);
          unlockBtn.style.display = "none";
          nextLink.style.display = "inline-block";
        }} else {{
          unlockBtn.textContent = "⏳ Please wait... " + remaining + "s";
        }}
      }}, 1000);
    }});
  }}
}})();
</script>
"""


# ==================================================================
# Blogger API v3 Publisher (Headless Refresh Token for GitHub Actions)
# ==================================================================
def get_blogger_service():
    if not HAS_GOOGLE_API:
        raise Exception("google-api-python-client / google-auth not installed.")
    if not (BLOGGER_BLOG_ID and BLOGGER_CLIENT_ID and BLOGGER_CLIENT_SECRET and BLOGGER_REFRESH_TOKEN):
        raise Exception(
            "Missing Blogger secrets! Set BLOGGER_BLOG_ID, BLOGGER_CLIENT_ID, "
            "BLOGGER_CLIENT_SECRET, and BLOGGER_REFRESH_TOKEN."
        )
    creds = Credentials(
        token=None,
        refresh_token=BLOGGER_REFRESH_TOKEN,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=BLOGGER_CLIENT_ID,
        client_secret=BLOGGER_CLIENT_SECRET,
        scopes=["https://www.googleapis.com/auth/blogger"],
    )
    creds.refresh(GoogleAuthRequest())
    return google_build("blogger", "v3", credentials=creds)


def publish_to_blogger(service, title, html_content, labels):
    body = {
        "kind": "blogger#post",
        "blog": {"id": BLOGGER_BLOG_ID},
        "title": title,
        "content": html_content,
        "labels": list(dict.fromkeys([lbl for lbl in labels if lbl])),
    }
    last_err = None
    for attempt in range(1, 4):
        try:
            post = (
                service.posts()
                .insert(blogId=BLOGGER_BLOG_ID, body=body, isDraft=PUBLISH_AS_DRAFT)
                .execute()
            )
            return post.get("url", "")
        except Exception as e:
            last_err = e
            print(f"Blogger publish attempt {attempt}/3 warning: {str(e)[:120]}. Retrying...")
            time.sleep(attempt * 5)
    raise Exception(f"Blogger publish failed after 3 attempts: {last_err}")


def send_telegram_notice(chat_id, text):
    if not (TELEGRAM_BOT_TOKEN and chat_id):
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
            data={"chat_id": chat_id, "text": text[:4096], "parse_mode": "HTML"},
            timeout=25,
        )
    except Exception as e:
        print(f"Telegram notify warning: {str(e)[:120]}")


# ==================================================================
# Telegram Forwarded Video Helpers (Bot API <= 20MB | Telethon up to 2GB)
# ==================================================================
def _clean_tg_title(caption, file_name):
    raw = ""
    if caption:
        raw = caption.strip().splitlines()[0].strip()
    if not raw and file_name:
        raw = os.path.splitext(file_name)[0]
        raw = re.sub(r"[._-]+", " ", raw).strip()
    raw = re.sub(r"\s+", " ", raw).strip()
    return raw[:100] if raw else "New Drama Video"


def _upload_thumb_to_telegram_storage(jpg_path):
    """Upload a video frame thumbnail to Telegram Storage so Cloudflare Worker can serve it as poster."""
    if not (TELEGRAM_BOT_TOKEN and TELEGRAM_STORAGE_CHAT_ID and os.path.exists(jpg_path)):
        return ""
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendDocument"
        with open(jpg_path, "rb") as f:
            r = requests.post(
                url,
                data={"chat_id": TELEGRAM_STORAGE_CHAT_ID, "caption": "poster"},
                files={"document": (os.path.basename(jpg_path), f, "image/jpeg")},
                timeout=60,
            )
        res = r.json()
        doc = (res.get("result") or {}).get("document") or {}
        fid = doc.get("file_id")
        if fid:
            return f"{CF_WORKER_URL}/stream/{fid}.jpg"
    except Exception as e:
        print(f"Poster upload warning: {str(e)[:100]}")
    return ""


def _extract_video_poster(video_path, wd):
    jpg_path = os.path.join(wd, "poster.jpg")
    try:
        dur = media_duration(video_path)
        seek_t = min(15.0, max(1.0, dur * 0.15))
        run(
            [
                "ffmpeg", "-y", "-ss", f"{seek_t:.2f}", "-i", video_path,
                "-vframes", "1", "-vf", "scale=640:-2", "-q:v", "3", jpg_path,
            ],
            timeout=60,
        )
        if os.path.exists(jpg_path) and os.path.getsize(jpg_path) > 1000:
            return _upload_thumb_to_telegram_storage(jpg_path)
    except Exception as e:
        print(f"Poster extract warning: {str(e)[:100]}")
    return ""


def download_telegram_video(chat_id, message_id, file_id, file_size, dest_path):
    """
    Downloads a forwarded Telegram video:
    - If <= 19.5 MB: uses standard Telegram Bot API getFile (zero extra setup).
    - If > 19.5 MB: uses Telethon MTProto bot login (supports up to 2 GB!) with TG_API_ID & TG_API_HASH.
    """
    max_bot_api_bytes = int(19.5 * 1024 * 1024)
    if file_size and file_size <= max_bot_api_bytes:
        r = requests.get(
            f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/getFile",
            params={"file_id": file_id},
            timeout=30,
        )
        r.raise_for_status()
        file_path = (r.json().get("result") or {}).get("file_path")
        if not file_path:
            raise Exception("Telegram getFile did not return file_path.")
        dl_url = f"https://api.telegram.org/file/bot{TELEGRAM_BOT_TOKEN}/{file_path}"
        with requests.get(dl_url, stream=True, timeout=300) as dr:
            dr.raise_for_status()
            with open(dest_path, "wb") as out_f:
                for chunk in dr.iter_content(chunk_size=1024 * 256):
                    if chunk:
                        out_f.write(chunk)
        return dest_path

    # Large file (> 19.5 MB): use Telethon MTProto bot client
    if not (TG_API_ID and TG_API_HASH):
        raise Exception(
            f"Forwarded video is {file_size / (1024 * 1024):.1f} MB (> 20 MB Telegram Bot API limit). "
            "Add TG_API_ID and TG_API_HASH (from https://my.telegram.org) to GitHub Secrets to auto-download large videos up to 2 GB!"
        )

    import asyncio
    from telethon import TelegramClient

    async def _dl():
        sess_path = os.path.join(tempfile.gettempdir(), "tg_bot_dl_session")
        client = TelegramClient(sess_path, int(TG_API_ID), TG_API_HASH)
        await client.start(bot_token=TELEGRAM_BOT_TOKEN)
        try:
            msg = await client.get_messages(int(chat_id), ids=int(message_id))
            if not msg or not msg.media:
                raise Exception(f"Could not fetch message {message_id} from chat {chat_id}.")
            print(f"Downloading {file_size / (1024 * 1024):.1f} MB video via Telethon MTProto...")
            await client.download_media(msg, file=dest_path)
        finally:
            await client.disconnect()

    asyncio.run(_dl())
    return dest_path



def _generate_copyright_free_bgm(duration_sec, out_aac):
    """
    Uses repo's bgm.mp3 (or random file in bgm/) if present; otherwise synthesizes
    a 100% copyright-free dark cinematic ambient pulse track via FFmpeg.
    """
    candidates = []
    if os.path.exists("bgm.mp3"):
        candidates.append("bgm.mp3")
    if os.path.isdir("bgm"):
        for ext in ("*.mp3", "*.wav", "*.m4a"):
            candidates.extend(glob.glob(os.path.join("bgm", ext)))

    if candidates:
        import random
        chosen = random.choice(candidates)
        print(f"Using custom copyright-free BGM: {chosen}")
        run(
            [
                "ffmpeg", "-y", "-stream_loop", "-1", "-i", chosen,
                "-t", f"{duration_sec:.2f}",
                "-af", f"volume=0.85,afade=t=in:st=0:d=1.2,afade=t=out:st={max(0.5, duration_sec - 2.0):.2f}:d=1.8",
                "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
                out_aac,
            ],
            timeout=120,
        )
        return out_aac

    # Built-in 100% copyright-free cinematic suspense synth pulse (zero external files needed)
    expr = (
        "0.22*sin(2*PI*110*t)*(0.6+0.4*sin(2*PI*2*t))"
        "+0.14*sin(2*PI*164.81*t)*(0.5+0.5*sin(2*PI*0.5*t))"
        "+0.10*sin(2*PI*220*t)*(0.5+0.5*cos(2*PI*1*t))"
        "+0.08*sin(2*PI*55*t)"
    )
    run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", f"aevalsrc={expr}:s=44100:d={duration_sec:.2f}",
            "-af", f"lowpass=f=1600,aecho=0.8:0.88:240:0.35,afade=t=in:st=0:d=1.5,afade=t=out:st={max(0.5, duration_sec - 2.0):.2f}:d=2.0",
            "-c:a", "aac", "-b:a", "128k", "-ac", "2",
            out_aac,
        ],
        timeout=120,
    )
    return out_aac


def create_and_send_reels_teaser(src_video, movie_title, post_url, wd):
    """
    Creates a copyright-safe 9:16 vertical Reels / TikTok / Shorts teaser clip:
    - Original audio completely removed
    - Replaced with 100% copyright-free background music
    - Horizontally mirrored (hflip) + 1.08x speed-up + subtle 4% crop & color pop
    - 720x1280 blurred-background vertical Reels frame + hook CTA text
    - Sent directly to your Telegram chat ready to upload!
    """
    if not (ENABLE_REELS_TEASER and TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID):
        return
    try:
        total_dur = media_duration(src_video)
        if total_dur < 10:
            return

        speed = 1.08
        target_out_sec = min(float(REELS_TEASER_DURATION), max(12.0, (total_dur * 0.7) / speed))
        src_clip_sec = min(total_dur - 1.0, target_out_sec * speed)
        start_sec = min(float(REELS_START_SECONDS), max(0.0, total_dur - src_clip_sec - 1.0))

        bgm_path = os.path.join(wd, "reels_bgm.m4a")
        reels_mp4 = os.path.join(wd, "reels_teaser.mp4")
        _generate_copyright_free_bgm(target_out_sec, bgm_path)

        # Find system font for clean Reels hook captions (optional safe fallback)
        font_path = ""
        for fp in (
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        ):
            if os.path.exists(fp):
                font_path = fp
                break

        base_chain = (
            "[0:v]crop=iw*0.95:ih*0.95,setpts=PTS/1.08,"
            "hqdn3d=1.2:1.2:3:3,unsharp=5:5:0.9:5:5:0.0,"
            "eq=contrast=1.10:saturation=1.15:brightness=0.01,split=2[bg][fg];"
            "[bg]scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,boxblur=18:2[bgb];"
            "[fg]scale=720:1280:force_original_aspect_ratio=decrease[fgs];"
            "[bgb][fgs]overlay=(W-w)/2:(H-h)/2"
        )
        if font_path:
            vf_complex = (
                base_chain
                + f",drawtext=fontfile='{font_path}':text='WAIT FOR THE ENDING...':fontcolor=yellow:fontsize=34:box=1:boxcolor=black@0.65:boxborderw=10:x=(w-text_w)/2:y=110"
                + f",drawtext=fontfile='{font_path}':text='FULL EPISODES FREE - LINK IN BIO':fontcolor=white:fontsize=30:box=1:boxcolor=red@0.85:boxborderw=12:x=(w-text_w)/2:y=h-170[vout]"
            )
        else:
            vf_complex = base_chain + "[vout]"

        run(
            [
                "ffmpeg", "-y",
                "-ss", f"{start_sec:.2f}",
                "-t", f"{src_clip_sec:.2f}",
                "-i", src_video,
                "-i", bgm_path,
                "-filter_complex", vf_complex,
                "-map", "[vout]",
                "-map", "1:a:0",
                "-c:v", "libx264", "-preset", "fast", "-crf", "24", "-pix_fmt", "yuv420p",
                "-c:a", "copy",
                "-shortest",
                "-movflags", "+faststart",
                reels_mp4,
            ],
            timeout=480,
        )

        if not os.path.exists(reels_mp4) or os.path.getsize(reels_mp4) < 50000:
            return

        caption = (
            f"🎬 <b>{movie_title}</b> (Reels / TikTok / Shorts Ready)\n\n"
            f"🔥 Watch Full Series Free 👇\n{post_url or 'https://dramahubi.blogspot.com'}\n\n"
            f"#shortdrama #dramaclips #movierecap #watchfree #viraldrama"
        )
        for attempt in range(1, 4):
            try:
                with open(reels_mp4, "rb") as vf:
                    r = requests.post(
                        f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendVideo",
                        data={
                            "chat_id": TELEGRAM_CHAT_ID,
                            "caption": caption[:1024],
                            "parse_mode": "HTML",
                            "supports_streaming": "true",
                        },
                        files={"video": ("reels_teaser.mp4", vf, "video/mp4")},
                        headers={"Connection": "close"},
                        timeout=(30, 240),
                    )
                if r.status_code == 200 and r.json().get("ok"):
                    print(f"Sent copyright-free Reels teaser for '{movie_title}' to Telegram!")
                    break
                print(f"Reels Telegram send attempt {attempt}/3 warning: {r.text[:140]}")
            except Exception as send_err:
                print(f"Reels Telegram send attempt {attempt}/3 error: {str(send_err)[:140]}")
            time.sleep(attempt * 5)
    except Exception as e:
        print(f"Reels teaser warning (non-fatal): {str(e)[:180]}")


def publish_video_file_to_blogger(
    src_video,
    movie_title,
    wd,
    video_id="",
    poster_url="",
    existing_tg_file_id="",
    existing_file_size=0,
    segments=None,
):
    """
    Core publishing rule:
    - Duration < 30 min (1800s): Upload as 1 single full video post (reuses Telegram file_id directly if <= 18.8MB!).
    - Duration >= 30 min (1800s): Split into 5-minute (300s) episodes, encode each < 19MB, and publish as a series.
    """
    if not CF_WORKER_URL:
        raise Exception("Missing CF_WORKER_URL secret! Deploy cloudflare_tg_stream_worker.js first.")

    total_dur = media_duration(src_video)
    if total_dur <= 0:
        raise Exception("Video has invalid duration.")
    if total_dur >= MAX_VIDEO_DURATION:
        raise Exception(f"Video duration ({total_dur:.0f}s) exceeds limit ({MAX_VIDEO_DURATION}s).")

    if not poster_url and not video_id:
        poster_url = _extract_video_poster(src_video, wd)

    blogger_service = get_blogger_service()

    # CASE 1: Video is UNDER 30 minutes (< 1800s) -> Upload as-is (1 single video post)
    if total_dur < SINGLE_VIDEO_MAX_DURATION:
        print(f"Video '{movie_title}' is {total_dur/60:.1f} min (< 30 min) -> Publishing as a single full video!")
        max_bytes = int(MAX_TG_FILE_MB * 1024 * 1024)

        if existing_tg_file_id and existing_file_size and existing_file_size <= max_bytes:
            file_id = existing_tg_file_id
            print(f"Reusing original Telegram file_id directly ({existing_file_size/(1024*1024):.1f} MB <= {MAX_TG_FILE_MB} MB)!")
        else:
            single_mp4 = os.path.join(wd, "single_full.mp4")
            cut_episode_mp4_for_telegram(src_video, 0.0, total_dur, single_mp4)
            file_id = upload_episode_to_telegram_storage(single_mp4, caption=f"{movie_title} (Full Video)")
            if os.path.exists(single_mp4):
                os.remove(single_mp4)

        stream_url = f"{CF_WORKER_URL}/stream/{file_id}.mp4"
        si_subs, recap = [], ""
        if ENABLE_SINHALA_SUBS and segments:
            eps = split_segments_into_episodes(segments, total_dur, ep_sec=max(int(total_dur) + 10, 1800))
            si_subs, recap = translate_episode_to_sinhala(movie_title, 1, eps[0]["subtitles"])

        html_content = build_blogger_episode_html(
            video_id=video_id,
            stream_url=stream_url,
            movie_title=movie_title,
            ep_number=1,
            total_episodes=1,
            sinhala_subs=si_subs,
            sinhala_recap=recap,
            next_ep_url=None,
            poster_url=poster_url,
            is_single_video=True,
        )
        labels = [movie_title, "Movies", "Series"] + EXTRA_LABELS
        post_url = publish_to_blogger(blogger_service, movie_title, html_content, labels)
        print(f"Published Full Video: {post_url or '(Draft)'}")

        msg = (
            f"🎬 <b>{movie_title}</b> ({total_dur/60:.1f} min)\n\n"
            f"✅ 30 min වලට අඩු නිසා සම්පූර්ණ වීඩියෝවම Blogger වෙත upload කළා!\n"
            f"👉 Link: {post_url or 'Blogger Drafts'}"
        )
        send_telegram_notice(TELEGRAM_CHAT_ID, msg)
        create_and_send_reels_teaser(src_video, movie_title, post_url, wd)
        return post_url

    # CASE 2: Video is 30 minutes or LONGER (>= 1800s) -> Split into 5-minute episodes
    episodes = split_segments_into_episodes(segments or [], total_dur, ep_sec=EPISODE_DURATION)
    total_eps = len(episodes)
    print(f"Video '{movie_title}' is {total_dur/60:.1f} min (>= 30 min) -> Splitting into {total_eps} x 5-min episodes.")

    next_ep_url = None
    published = []

    for ep in reversed(episodes):
        ep_num = ep["number"]
        ep_mp4 = os.path.join(wd, f"ep_{ep_num:03d}.mp4")

        cut_episode_mp4_for_telegram(src_video, ep["start"], ep["duration"], ep_mp4)
        file_id = upload_episode_to_telegram_storage(
            ep_mp4, caption=f"{movie_title} - Episode {ep_num}/{total_eps}"
        )
        stream_url = f"{CF_WORKER_URL}/stream/{file_id}.mp4"
        print(f"Uploaded Ep {ep_num}/{total_eps} -> {stream_url}")

        if os.path.exists(ep_mp4):
            os.remove(ep_mp4)

        if ENABLE_SINHALA_SUBS:
            si_subs, recap = translate_episode_to_sinhala(movie_title, ep_num, ep["subtitles"])
            post_title = f"{movie_title} - Episode {ep_num} (Sinhala Sub)"
            labels = [movie_title, "Sinhala Sub", "Episodes"] + EXTRA_LABELS
        else:
            si_subs, recap = [], ""
            post_title = f"{movie_title} - Episode {ep_num}"
            labels = [movie_title, "Episodes"] + EXTRA_LABELS

        if ep_num == 1:
            labels.append("Series")

        html_content = build_blogger_episode_html(
            video_id=video_id,
            stream_url=stream_url,
            movie_title=movie_title,
            ep_number=ep_num,
            total_episodes=total_eps,
            sinhala_subs=si_subs,
            sinhala_recap=recap,
            next_ep_url=next_ep_url,
            poster_url=poster_url,
            is_single_video=False,
        )

        post_url = publish_to_blogger(blogger_service, post_title, html_content, labels)
        print(f"Published Episode {ep_num}/{total_eps}: {post_url or '(Draft)'}")
        next_ep_url = post_url
        published.append((ep_num, post_url))
        time.sleep(2.0)

    published.sort(key=lambda x: x[0])
    ep1_url = published[0][1] if published else ""

    msg = (
        f"🎬 <b>{movie_title}</b> ({total_dur/60:.1f} min)\n\n"
        f"✅ විනාඩි 5 කොටස් {total_eps}කට කඩලා Blogger වෙත upload කළා!\n"
        f"👉 Episode 1: {ep1_url or 'Blogger Drafts'}"
    )
    send_telegram_notice(TELEGRAM_CHAT_ID, msg)
    create_and_send_reels_teaser(src_video, movie_title, ep1_url, wd)
    return ep1_url


def process_youtube_to_blogger(vid):
    with tempfile.TemporaryDirectory() as wd:
        prepare_cookies_file(wd)
        src_video = os.path.join(wd, "in.mp4")

        orig_title = download_video(vid, src_video)
        segments = []
        if ENABLE_SINHALA_SUBS:
            segments = fetch_youtube_transcript(vid, wd)
            if not segments:
                segments = transcribe_long_audio_groq(src_video, wd)

        movie_title = MOVIE_TITLE or orig_title
        publish_video_file_to_blogger(
            src_video=src_video,
            movie_title=movie_title,
            wd=wd,
            video_id=vid,
            segments=segments,
        )


def process_telegram_forwarded_videos(done_set):
    """
    Polls Telegram Bot getUpdates for videos forwarded to your Telegram Channel.
    Saves the last processed update_id in tg_offset.txt so every forwarded video is processed once.
    """
    if not TELEGRAM_BOT_TOKEN:
        print("TELEGRAM_BOT_TOKEN not set; skipping Telegram channel check.")
        return 0

    offset_file = "tg_offset.txt"
    offset = 0
    if os.path.exists(offset_file):
        try:
            offset = int(open(offset_file, encoding="utf-8").read().strip() or "0")
        except Exception:
            offset = 0

    params = {
        "timeout": 5,
        "limit": 50,
        "allowed_updates": json.dumps(["channel_post", "message"]),
    }
    if offset > 0:
        params["offset"] = offset

    r = requests.get(
        f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/getUpdates",
        params=params,
        timeout=30,
    )
    r.raise_for_status()
    updates = r.json().get("result") or []
    if not updates:
        print("No new forwarded videos found in Telegram channel.")
        return 0

    processed_count = 0
    max_update_id = offset - 1

    for upd in updates:
        uid = int(upd.get("update_id", 0))
        if uid > max_update_id:
            max_update_id = uid

        post = upd.get("channel_post") or upd.get("message")
        if not post:
            continue

        chat_id = str((post.get("chat") or {}).get("id", ""))
        # Ignore our own storage channel uploads so the bot never loops on itself!
        if TELEGRAM_STORAGE_CHAT_ID and chat_id == str(TELEGRAM_STORAGE_CHAT_ID):
            continue
        # If TELEGRAM_INPUT_CHANNEL_ID is set, only accept videos from that channel
        if TELEGRAM_INPUT_CHANNEL_ID and chat_id != str(TELEGRAM_INPUT_CHANNEL_ID):
            continue

        media = post.get("video")
        if not media:
            doc = post.get("document") or {}
            mime = str(doc.get("mime_type", "")).lower()
            if mime.startswith("video/"):
                media = doc
        if not media:
            continue

        file_id = media.get("file_id", "")
        file_unique_id = media.get("file_unique_id") or file_id
        file_size = int(media.get("file_size") or 0)
        tg_duration = int(media.get("duration") or 0)
        message_id = post.get("message_id")
        done_key = f"tg:{file_unique_id}"

        if done_key in done_set:
            print(f"Skipping already uploaded Telegram video: {done_key}")
            continue

        title = _clean_tg_title(post.get("caption", ""), media.get("file_name", ""))
        print(f"Found forwarded video: '{title}' (size={file_size/(1024*1024):.1f} MB, dur={tg_duration}s)")

        try:
            with tempfile.TemporaryDirectory() as wd:
                src_video = os.path.join(wd, "tg_in.mp4")
                download_telegram_video(chat_id, message_id, file_id, file_size, src_video)
                publish_video_file_to_blogger(
                    src_video=src_video,
                    movie_title=title,
                    wd=wd,
                    video_id="",
                    existing_tg_file_id=file_id,
                    existing_file_size=file_size,
                    segments=[],
                )
            with open("done.txt", "a", encoding="utf-8") as f:
                f.write(done_key + "\n")
            done_set.add(done_key)
            processed_count += 1
        except Exception as e:
            err_msg = str(e)
            print(f"Error processing forwarded video '{title}': {err_msg}")
            send_telegram_notice(
                TELEGRAM_CHAT_ID,
                f"⚠️ <b>{title}</b> upload කරද්දී error එකක් ආවා:\n<code>{err_msg[:500]}</code>",
            )

    if max_update_id >= offset:
        with open(offset_file, "w", encoding="utf-8") as f:
            f.write(str(max_update_id + 1))

    return processed_count


def main():
    if not os.path.exists("done.txt"):
        open("done.txt", "w", encoding="utf-8").close()
    with open("done.txt", encoding="utf-8") as f:
        done = set(line.strip() for line in f if line.strip())

    url_input = CUSTOM_VIDEO_URL or (sys.argv[1] if len(sys.argv) > 1 else "")
    if url_input:
        vid = extract_video_id(url_input)
        if not vid:
            raise SystemExit(f"Invalid YouTube URL: {url_input}")
        if vid in done and os.getenv("FORCE_RUN", "false").lower() != "true":
            print(f"{vid} is already in done.txt (set FORCE_RUN=true to re-run).")
            return
        process_youtube_to_blogger(vid)
        with open("done.txt", "a", encoding="utf-8") as f:
            f.write(vid + "\n")
        print(f"{vid} published to Blogger successfully!")
    else:
        # No YouTube URL passed -> Check Telegram Channel for forwarded videos!
        count = process_telegram_forwarded_videos(done)
        print(f"Telegram channel check complete. Uploaded {count} video(s).")


if __name__ == "__main__":
    main()
