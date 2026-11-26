// Namaste Buddha ERP - public proxy with self-healing upstream discovery.
// The PC publishes its current tunnel URL to the ntfy.sh address book, so the
// origin never goes stale when the quick-tunnel address rotates.
const FALLBACK = "https://blackberry-browse-wives-publisher.trycloudflare.com";
const DISCOVERY = "https://ntfy.sh/nb-erp-c58a1d72f3/json?poll=1&since=12h";
let cached = { url: "", at: 0 };

async function currentTarget() {
  if (cached.url && Date.now() - cached.at < 60000) return cached.url;
  try {
    const resp = await fetch(DISCOVERY, { cf: { cacheTtl: 30 } });
    const lines = (await resp.text()).trim().split("\n").filter(Boolean);
    for (let i = lines.length - 1; i >= 0; i--) {
      try {
        const item = JSON.parse(lines[i]);
        const msg = String(item.message || "").trim();
        if (/^https:\/\/[^\s]{6,190}$/.test(msg)) {
          cached = { url: msg.replace(/\/+$/, ""), at: Date.now() };
          return cached.url;
        }
      } catch (e) { }
    }
  } catch (e) { }
  return cached.url || FALLBACK;
}

export default {
  async fetch(request) {
    const url = new URL(request.url);
    const target = await currentTarget();
    if (url.pathname === "/__target") {
      return new Response(target, { headers: { "content-type": "text/plain" } });
    }
    const headers = new Headers(request.headers);
    headers.delete("host");
    headers.delete("accept-encoding");
    headers.delete("cf-connecting-ip");
    headers.delete("cf-ipcountry");
    headers.delete("cf-ray");
    headers.delete("cf-visitor");
    headers.delete("x-forwarded-proto");
    headers.delete("x-real-ip");
    const init = { method: request.method, headers, redirect: "manual" };
    if (request.method !== "GET" && request.method !== "HEAD") {
      init.body = request.body;
    }
    try {
      const resp = await fetch(target + url.pathname + url.search, init);
      const respHeaders = new Headers(resp.headers);
      respHeaders.delete("content-encoding");
      respHeaders.delete("content-length");
      respHeaders.delete("transfer-encoding");
      return new Response(resp.body, {
        status: resp.status,
        statusText: resp.statusText,
        headers: respHeaders
      });
    } catch (err) {
      return new Response(
        "Namaste Buddha ERP is temporarily unreachable. Please retry in a moment.",
        { status: 502, headers: { "content-type": "text/plain" } }
      );
    }
  }
};
