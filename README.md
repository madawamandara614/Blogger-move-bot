# CineSL Blogger Auto-Episode Bot (Telegram Unlimited Storage + Cloudflare Worker)

## Repo Files Included
- `blogger_episode_bot.py` — Main bot (YouTube download -> 5-min 480p MP4 -> Telegram Storage -> Sinhala Subtitles -> Blogger Auto-Upload)
- `.github/workflows/blogger.yml` — One-click GitHub Actions workflow
- `requirements.txt` — Python dependencies
- `cloudflare_tg_stream_worker.js` — Paste into Cloudflare Workers (free unlimited streaming proxy)
- `cinepulse_sinhala_theme_v3.xml` — Upload to Blogger -> Theme -> Restore -> Upload
- `get_blogger_refresh_token.py` — Run once on your PC to generate `BLOGGER_REFRESH_TOKEN`

## Required GitHub Secrets (Settings -> Secrets and variables -> Actions)
- `BLOGGER_BLOG_ID`
- `BLOGGER_CLIENT_ID` (or `YT_CLIENT_ID`)
- `BLOGGER_CLIENT_SECRET` (or `YT_CLIENT_SECRET`)
- `BLOGGER_REFRESH_TOKEN`
- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_STORAGE_CHAT_ID` (Private Telegram channel ID where your bot is Admin)
- `CF_WORKER_URL` (e.g. `https://your-worker.yourname.workers.dev`)
- `GEMINI_API_KEYS` (or `GEMINI_API_KEY`)
- `GROQ_API_KEY` (fallback transcription & translation)
- `DIRECT_LINK_URL` (Adsterra / Monetag Direct Link for Next Episode Unlock button)
- Optional: `TELEGRAM_CHAT_ID`, `TELEGRAM_CHANNEL_ID`, `COMMUNITY_JOIN_URL`, `YT_COOKIES_B64`, `RAPIDAPI_KEY`
