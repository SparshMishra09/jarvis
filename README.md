# J.A.R.V.I.S.

A JARVIS-style voice assistant with an animated arc-reactor HUD, built to run on modest
hardware. It listens, thinks, searches the live web, and talks back — all in the browser,
with a tiny local proxy in front of the LLM.

> "Sometimes you gotta run before you can walk." — Phase A prototype

![J.A.R.V.I.S. idle](docs/screenshot-idle.png)

---

## What it is

This is the **Phase A prototype** of a personal voice assistant inspired by Tony Stark's
J.A.R.V.I.S. You speak, it answers out loud, and the on-screen reactor reacts to every
state — idle, listening, thinking, speaking. When a question needs current facts, it
searches the web and grounds its answer in fresh results.

It is deliberately lightweight: the heavy lifting (speech + language) runs through the
browser's built-in Web Speech API and the Groq API, so it needs **no GPU and no model
downloads**. A single Python file (`proxy.py`, standard library only) serves the page,
keeps the API key secret, and performs web search.

---

## Features

- **Always-on voice loop** — click once to grant the mic, then just talk. No push-to-talk.
- **Animated arc-reactor HUD** — Canvas 2D, 60 fps, mic-reactive, four visual states.
- **Live web search** — grounds answers in current results; shows the sources it used.
- **Conversational replies** — concise, in-character, spoken aloud with sentence chunking.
- **Robust by design** — self-healing speech loop, echo cooldown, noise filtering, retries.

| Idle | Listening | Web-grounded answer |
|---|---|---|
| ![idle](docs/screenshot-idle.png) | ![listening](docs/screenshot-listening.png) | ![search](docs/screenshot-search.png) |

---

## Quick start

**Requirements:** Windows / macOS / Linux, Python 3.9+, and Chrome or Edge (the Web Speech
API is required — Firefox and Safari are not supported).

```bash
# 1. clone
git clone https://github.com/<you>/jarvis.git
cd jarvis

# 2. add your Groq API key (free at https://console.groq.com/keys)
cp .env.example .env        # then edit .env and paste your key

# 3. run
python proxy.py
```

The browser opens automatically at `http://127.0.0.1:8765/jarvis-prototype.html`.
Allow the microphone when prompted — JARVIS is then live. Just speak.

> **Tip:** headphones are recommended. Without them the mic can pick up JARVIS's own
> voice (there is a 500 ms cooldown to reduce this, but headphones eliminate it).

---

## How it works

```
 microphone ──▶ Web Speech API (STT, en-IN)
                      │
                      ▼
             ┌───────────────────┐
             │  proxy.py :8765   │   adds the API key server-side,
             │                   │   runs DuckDuckGo search when needed
             └────────┬──────────┘
                      │
        ┌─────────────┴─────────────┐
        ▼                           ▼
  DuckDuckGo Lite            Groq  openai/gpt-oss-20b
  (keyless search)           (chat completion)
        │                           │
        └─────────────┬─────────────┘
                      ▼
             reply + sources ──▶ speechSynthesis (TTS) + HUD
```

### Why a proxy at all?

1. **The API key never reaches the browser.** `proxy.py` injects the `Authorization`
   header server-side.
2. **Groq does not send CORS headers**, so a browser cannot call it directly.
3. **Web search** runs server-side where there are no CORS limits.

### Web search modes

The `WEB · AUTO` button cycles three modes:

| Mode | Behaviour |
|---|---|
| `AUTO` | Searches only when the query looks informational (ends with `?`, or contains hints like *latest*, *news*, *who is*, *price*, *weather*, *2026*). Default. |
| `ON`   | Always searches before answering. |
| `OFF`  | Never searches — fastest, purely from the model's knowledge. |

Search results are injected as extra context with today's date, and the source list is
rendered under the reply.

---

## Project layout

```
jarvis/
├── proxy.py                  # HTTP server + Groq forwarder + web search (stdlib only)
├── jarvis-prototype.html     # the HUD: canvas reactor, STT, TTS, chat wiring
├── jarvis-research.html      # research report on the lightweight model stack
├── jarvis-implementation-plan.html  # full build spec (edge cases, risks, phases)
├── docs/                     # screenshots
├── .env.example              # API key template
└── README.md
```

---

## Configuration

| Setting | Where | Default |
|---|---|---|
| API key | `.env` → `GROQ_API_KEY` | *(required)* |
| Port | `proxy.py` → `PORT` | `8765` |
| Model | `jarvis-prototype.html` → `fetchReply` | `openai/gpt-oss-20b` |
| Search mode | `WEB` button in the HUD | `AUTO` |

### The one setting that matters most

`gpt-oss-20b` is a **reasoning model**: its hidden reasoning tokens count against
`max_tokens`. Without a cap, a question that triggers heavy reasoning can consume the whole
budget, leaving the spoken reply truncated or empty. The client therefore always sends:

```js
reasoning_effort: 'low'
```

If you change models, keep this in mind — it is the difference between "JARVIS answers
everything" and "JARVIS goes silent on some questions".

---

## API reference (proxy)

| Endpoint | Body | Returns |
|---|---|---|
| `POST /api/chat` | `{ model, messages, max_tokens, temperature, reasoning_effort, search }` | Groq response + `{ searched, sources[] }` |
| `POST /api/search` | `{ query, n }` | `{ query, results:[{title,url,snippet}] }` |
| `GET /*` | — | static files |

---

## Roadmap

- [x] **Phase A** — browser prototype (Web Speech API + Groq + web search)
- [ ] **Phase B** — native engine: Moonshine Streaming STT + Kokoro TTS + openWakeWord,
      browser HUD over a local WebSocket. Removes the browser speech dependency and runs
      the "Hey JARVIS" wake word.
- [ ] **Phase C** — fully offline brain (llama.cpp + a small local model)

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| "Cannot reach proxy" | Make sure `python proxy.py` is running. |
| Status says *microphone required* | Click anywhere on the page, then allow mic access. |
| Nothing is heard | Use Chrome or Edge; check the OS mic permission and input device. |
| JARVIS answers himself | Wear headphones, or lower speaker volume. |
| A question comes back empty | Search is on but the model was terse — just ask again. |
| Groq `429` / Cloudflare `1010` | Requests are too fast; the proxy already retries with backoff. |

---

## Notes & limitations

- Web search uses a **scraped** DuckDuckGo endpoint. It is keyless and free, but it is not
  an official API and can rate-limit under heavy use. Swapping in a proper search API
  (Tavily / Brave) is a drop-in change in `proxy.py` if you want a guaranteed SLA.
- The prototype relies on the browser's Web Speech API, so voice quality and accuracy are
  whatever your browser provides. Phase B replaces this with on-device models.
- Indian English (`en-IN`) is used for speech recognition by default.

---

## License

Personal project. Add a license if you intend to redistribute.
