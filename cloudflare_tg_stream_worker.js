/**
 * Cloudflare Worker: Unlimited Telegram Video Stream Proxy for Blogger HTML5 <video>
 *
 * Setup (2 minutes, 100% Free):
 * 1. Go to Cloudflare Dashboard -> Workers & Pages -> Create Worker.
 * 2. Paste this code and click "Deploy".
 * 3. Go to Worker Settings -> Variables and Secrets -> Add Secret:
 *      Name:  TELEGRAM_BOT_TOKEN
 *      Value: <Your Telegram Bot Token>
 * 4. Copy your Worker URL (e.g. https://movie-stream.yourname.workers.dev)
 *    and save it in GitHub Secrets as CF_WORKER_URL!
 */

export default {
  async fetch(request, env, ctx) {
    if (request.method === "OPTIONS") {
      return new Response(null, {
        headers: {
          "Access-Control-Allow-Origin": "*",
          "Access-Control-Allow-Methods": "GET, HEAD, OPTIONS",
          "Access-Control-Allow-Headers": "Range",
        },
      });
    }

    const url = new URL(request.url);
    const match = url.pathname.match(/^\/stream\/([A-Za-z0-9_-]+)(?:\.mp4)?$/);
    if (!match) {
      return new Response("CineSL Telegram Video Stream Worker is running.", { status: 200 });
    }

    const fileId = match[1];
    const botToken = env.TELEGRAM_BOT_TOKEN;
    if (!botToken) {
      return new Response("Missing TELEGRAM_BOT_TOKEN secret in Worker settings.", { status: 500 });
    }

    // 1. Resolve Telegram file_path (cached at Cloudflare Edge for 25 minutes)
    const cache = caches.default;
    const pathCacheKey = new Request(`https://tg-path-cache.internal/${fileId}`);
    let filePath = null;

    const cachedPathRes = await cache.match(pathCacheKey);
    if (cachedPathRes) {
      filePath = await cachedPathRes.text();
    } else {
      const apiUrl = `https://api.telegram.org/bot${botToken}/getFile?file_id=${encodeURIComponent(fileId)}`;
      const tgRes = await fetch(apiUrl);
      if (!tgRes.ok) {
        return new Response("Failed to resolve Telegram file_id.", { status: 502 });
      }
      const tgJson = await tgRes.json();
      if (!tgJson.ok || !tgJson.result || !tgJson.result.file_path) {
        return new Response("Telegram file not found or exceeds 20MB Bot API limit.", { status: 404 });
      }
      filePath = tgJson.result.file_path;
      ctx.waitUntil(
        cache.put(
          pathCacheKey,
          new Response(filePath, {
            headers: { "Cache-Control": "public, max-age=1500" },
          })
        )
      );
    }

    // 2. Stream MP4 directly from Telegram with HTTP Range support (for seeking/scrubbing)
    const tgFileUrl = `https://api.telegram.org/file/bot${botToken}/${filePath}`;
    const rangeHeader = request.headers.get("Range");
    const fetchHeaders = {};
    if (rangeHeader) {
      fetchHeaders["Range"] = rangeHeader;
    }

    const upstream = await fetch(tgFileUrl, { headers: fetchHeaders });
    const respHeaders = new Headers(upstream.headers);
    respHeaders.set("Content-Type", "video/mp4");
    respHeaders.set("Accept-Ranges", "bytes");
    respHeaders.set("Access-Control-Allow-Origin", "*");
    respHeaders.set("Cache-Control", "public, max-age=3600");
    respHeaders.delete("Content-Disposition");

    return new Response(upstream.body, {
      status: upstream.status,
      statusText: upstream.statusText,
      headers: respHeaders,
    });
  },
};
