#!/usr/bin/env python3
"""
JARVIS Phase A proxy — HTTP server + Groq forwarder + live web search.

Serves the prototype HUD, adds the Authorization header server-side, and can
ground replies in fresh web results (keyless DuckDuckGo search).

Usage:
    python proxy.py
    # then open http://127.0.0.1:8765/jarvis-prototype.html

Endpoints:
    GET  /                 static files (jarvis-prototype.html, ...)
    POST /api/chat         { model, messages, max_tokens, temperature,
                             reasoning_effort, search: "auto"|"on"|"off" }
                           -> Groq response + { sources:[...], searched:bool }
    POST /api/search       { query } -> { query, results:[...] }   (debug/direct)
"""
import json, os, re, time, html, datetime, urllib.request, urllib.error, urllib.parse, webbrowser
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler

# ------------------------------------------------------------------
# Config
# ------------------------------------------------------------------
KEY = os.environ.get("GROQ_API_KEY")
ENV_PATH = os.path.join(os.path.dirname(__file__), ".env")
if not KEY and os.path.exists(ENV_PATH):
    with open(ENV_PATH, "r", encoding="utf-8") as f:
        for line in f:
            if line.strip().startswith("GROQ_API_KEY="):
                KEY = line.strip().split("=", 1)[1].strip().strip('"').strip("'")
                break
if not KEY:
    raise SystemExit(
        "ERROR: no Groq API key found.\n"
        "  Copy .env.example to .env and set GROQ_API_KEY=...\n"
        "  (or export GROQ_API_KEY in your shell).\n"
        "  Free key: https://console.groq.com/keys"
    )

PORT = 8765
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"

BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

# Words that signal a query wants fresh / factual information.
_SEARCH_HINTS = (
    "latest", "newest", "recent", "recently", "current", "currently", "today",
    "tonight", "yesterday", "tomorrow", "this week", "this month", "this year",
    "now", "right now", "upcoming", "live", "breaking", "news", "headline",
    "who is", "who won", "what is", "what's", "whats", "when did", "when is",
    "where is", "how much", "how many", "price of", "price", "cost", "stock",
    "weather", "temperature", "forecast", "score", "release date", "released",
    "update", "updated", "2024", "2025", "2026", "2027",
)


# ------------------------------------------------------------------
# Web search (keyless, via DuckDuckGo Lite)
# ------------------------------------------------------------------
def _strip_tags(s: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", s)).strip()


def _unwrap_ddg(href: str) -> str:
    """DuckDuckGo wraps result links as //duckduckgo.com/l/?uddg=<encoded>."""
    if "uddg=" not in href:
        return href
    try:
        full = "https:" + href if href.startswith("//") else href
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(full).query)
        return qs.get("uddg", [""])[0] or href
    except Exception:
        return href


def web_search(query: str, n: int = 5, timeout: int = 20):
    """Return up to n {title,url,snippet} results. Never raises."""
    try:
        url = "https://lite.duckduckgo.com/lite/?q=" + urllib.parse.quote(query)
        req = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA})
        page = urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "ignore")

        titles = re.findall(r"<a[^>]*class='result-link'[^>]*>(.*?)</a>", page, re.S)
        hrefs = re.findall(r"<a[^>]*href=\"([^\"]+)\"[^>]*class='result-link'", page, re.S)
        snips = re.findall(r"<td class='result-snippet'>(.*?)</td>", page, re.S)

        out = []
        for i in range(min(n, len(titles))):
            out.append({
                "title": _strip_tags(titles[i]),
                "url": _unwrap_ddg(hrefs[i]) if i < len(hrefs) else "",
                "snippet": _strip_tags(snips[i]) if i < len(snips) else "",
            })
        return out
    except Exception as e:
        print(f"[search] failed: {type(e).__name__}: {e}")
        return []


def needs_search(text: str) -> bool:
    t = (text or "").lower()
    if len(t.split()) < 2:
        return False
    if text.strip().endswith("?"):
        return True
    return any(h in t for h in _SEARCH_HINTS)


def build_context(query: str, results) -> str:
    today = datetime.date.today().isoformat()
    lines = [f'Fresh web search results for "{query}" (retrieved {today}):']
    for i, r in enumerate(results, 1):
        snippet = r["snippet"] or "(no snippet)"
        lines.append(f"{i}. {r['title']} — {snippet} [{r['url']}]")
    lines.append(
        "Use these results when relevant and prefer them over your training data "
        "for anything time-sensitive. Do not read URLs aloud; answer naturally in "
        "plain prose. If the results are irrelevant, ignore them."
    )
    return "\n".join(lines)


# ------------------------------------------------------------------
# HTTP handler
# ------------------------------------------------------------------
class Handler(SimpleHTTPRequestHandler):
    def log_message(self, fmt, *args):
        if args and isinstance(args[0], str) and "/api/" in args[0]:
            print(f"[{self.log_date_time_string()}] {args[0]}")

    # ---- CORS: emitted exactly ONCE per response, from end_headers() ----
    def end_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        super().end_headers()

    def do_OPTIONS(self):
        self.send_response(200)
        self.end_headers()

    def do_POST(self):
        if self.path == "/api/chat":
            self._proxy_chat()
        elif self.path == "/api/search":
            self._direct_search()
        else:
            self.send_error(404)

    # ---- helpers ----
    def _send_json(self, status, payload: bytes):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        try:
            self.wfile.write(payload)
        except BrokenPipeError:
            pass

    def _read_json(self):
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def _forward(self, body_bytes, attempts=3):
        """POST to Groq, retrying transient failures."""
        last = None
        for i in range(attempts):
            req = urllib.request.Request(
                GROQ_URL, data=body_bytes,
                headers={
                    "Authorization": f"Bearer {KEY}",
                    "Content-Type": "application/json",
                    "User-Agent": "JARVIS-Proxy/0.3.0 (Windows; Personal Project)",
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    return resp.status, resp.read()
            except urllib.error.HTTPError as e:
                payload = e.read()
                last = (e.code, payload)
                transient = e.code in (429, 500, 502, 503, 504) or b"1010" in payload
                if transient and i < attempts - 1:
                    time.sleep(0.8 * (i + 1))
                    continue
                return e.code, payload
            except Exception as e:
                last = (502, json.dumps({"error": f"upstream error: {e}"}).encode())
                if i < attempts - 1:
                    time.sleep(0.8 * (i + 1))
                    continue
                return last
        return last

    # ---- POST /api/search ----
    def _direct_search(self):
        try:
            data = self._read_json()
            q = (data.get("query") or "").strip()
            results = web_search(q, int(data.get("n", 5))) if q else []
            self._send_json(200, json.dumps({"query": q, "results": results}).encode())
        except Exception as e:
            self._send_json(400, json.dumps({"error": str(e)}).encode())

    # ---- POST /api/chat ----
    def _proxy_chat(self):
        try:
            data = self._read_json()
        except Exception as e:
            self._send_json(400, json.dumps(
                {"error": {"message": f"invalid JSON body: {e}"}}).encode())
            return

        try:
            messages = data.get("messages") or []
            mode = str(data.get("search", "auto")).lower()

            # last user turn = what we search for
            user_text = ""
            for m in reversed(messages):
                if m.get("role") == "user":
                    user_text = m.get("content") or ""
                    break

            do_search = mode == "on" or (mode == "auto" and needs_search(user_text))
            sources = []
            if do_search and user_text:
                sources = web_search(user_text, 5)
                if sources:
                    messages = list(messages) + [
                        {"role": "system", "content": build_context(user_text, sources)}
                    ]

            data["messages"] = messages
            data.pop("search", None)

            time.sleep(0.2)  # gentle pacing vs Cloudflare
            status, payload = self._forward(json.dumps(data).encode("utf-8"))

            # Augment the Groq response with our search metadata.
            if status == 200:
                try:
                    obj = json.loads(payload.decode("utf-8"))
                    obj["searched"] = bool(sources)
                    obj["sources"] = sources
                    payload = json.dumps(obj).encode("utf-8")
                except Exception:
                    pass

            self._send_json(status, payload)
        except Exception as e:
            self._send_json(500, json.dumps({"error": str(e)}).encode())


def main():
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    url = f"http://127.0.0.1:{PORT}/jarvis-prototype.html"
    print("=" * 58)
    print(" J.A.R.V.I.S. Phase A proxy  (+ live web search)")
    print(f" Serving at {url}")
    print(" Press Ctrl+C to stop")
    print("=" * 58)
    try:
        webbrowser.open(url)
    except Exception:
        pass
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nShutdown.")
        srv.shutdown()


if __name__ == "__main__":
    main()
