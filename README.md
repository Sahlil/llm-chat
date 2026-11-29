# LLM Chat

Lightweight GUI + API gateway for [Ollama](https://ollama.com/). Single Python file (`server.py`), zero pip dependencies. Serves a web UI and proxies inference requests to a local Ollama instance — keeping Ollama safely on `127.0.0.1` while exposing a secured, feature-rich endpoint to your network.

## Features

| Feature | Description |
|---------|-------------|
| **Zero deps** | Python stdlib only (`http.server`, `urllib`, `html.parser`, `concurrent.futures`) |
| **GUI** | `index.html` — chat UI with model selector, web search toggle, JSON mode, system prompt editor, streaming responses |
| **API** | OpenAI-compatible (`/v1/*`), Ollama native (`/api/*`), plus `/api/web-chat` (search-augmented) |
| **Auth** | HTTP Basic Auth for GUI, Bearer token for API (multiple keys supported) |
| **Web search** | DuckDuckGo HTML, Bing, SearXNG, or `ddgs` lib — auto-fallback, URL extraction from messages, relevance filtering |
| **Safety** | Blocks private/internal URLs (SSRF protection), enforces public IP resolution, configurable timeouts |
| **Resource limits** | Max request body, max output tokens, keep-alive enforcement, CPU/memory limits via systemd |
| **Streaming** | Full SSE/NDJSON streaming with status updates and source citations |

## Quick Start

```bash
# Requirements: Python 3.10+, Ollama running on localhost:11434
git clone <this-repo>
cd llm-chat

# Set password for GUI (optional but recommended)
export CHAT_PASSWORD="your-gui-password"

# Set API keys (comma-separated, optional)
export CHAT_API_KEYS="sk-key1,sk-key2"

# Run
python3 server.py
# -> http://0.0.0.0:8090
```

Open the URL in a browser. Enter username `admin` and your `CHAT_PASSWORD`.

## Configuration

All settings via environment variables:

| Variable | Default | Description |
|----------|---------|-------------|
| `CHAT_HOST` | `0.0.0.0` | Bind address |
| `CHAT_PORT` | `8090` | Listen port |
| `CHAT_USER` | `admin` | Basic Auth username |
| `CHAT_PASSWORD` | `""` | GUI password (empty = disabled) |
| `CHAT_API_KEYS` | `""` | Comma-separated Bearer tokens for API |
| `DEFAULT_THINK` | `false` | Default `think` for `/api/chat`, `/api/generate` |
| `ALLOW_THINK` | `false` | If `false`, force-disable thinking on all endpoints (recommended for weak CPU) |
| `MAX_OUTPUT_TOKENS` | `1024` | Cap `num_predict` / `max_tokens` per request (`0` = unlimited) |
| `KEEP_ALIVE` | `""` | e.g. `5m` — force model unload after idle (native `/api/*` only) |
| `OLLAMA_ADDR` | `127.0.0.1` | Ollama host |
| `OLLAMA_PORT` | `11434` | Ollama port |
| `WEB_RESULTS` | `5` | Max search results to consider |
| `WEB_PAGES` | `2` | Max pages to fetch per query |
| `WEB_PAGE_CHARS` | `2500` | Max chars per fetched page |
| `WEB_TIMEOUT` | `12` | HTTP timeout (seconds) for web fetch |
| `WEB_NUM_CTX` | `8192` | Min context window for web-chat |
| `HTTPS_PROXY` | `""` | Proxy for outbound web requests |
| `SEARXNG_URL` | `""` | Self-hosted SearXNG base URL (e.g. `http://127.0.0.1:8888`) |

**Security note:** If both `CHAT_PASSWORD` and `CHAT_API_KEYS` are empty, all access is open (testing only).

## API Endpoints

### OpenAI-compatible (`/v1/`)

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/v1/models` | List models (proxies `/api/tags`) |
| `POST` | `/v1/chat/completions` | Chat completion (streaming supported) |
| `POST` | `/v1/completions` | Legacy completion |
| `POST` | `/v1/embeddings` | Embeddings |

Auth: `Authorization: Bearer <key>`

### Ollama Native (`/api/`)

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/api/tags` | List models |
| `GET` | `/api/version` | Ollama version |
| `POST` | `/api/chat` | Chat (streaming) |
| `POST` | `/api/generate` | Generate (streaming) |
| `POST` | `/api/embed` | Embeddings |

Auth: `Authorization: Bearer <key>`

### Web-Augmented Chat

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/api/web-chat` | Same as `/api/chat` but: extracts URLs from last user message OR searches web, fetches pages, injects content, returns `sources` array + optional `web_error` |

**Streaming response format (NDJSON):**
```json
{"status": "Mencari di web: query"}
{"sources": [{"title": "...", "url": "..."}], "web_error": ""}
{"message": {"content": "token"}, "done": false}
{"message": {"content": "token"}, "done": true, "eval_count": 123, ...}
```

**Non-streaming:** Returns full Ollama response with added `sources` and `web_error` fields.

### Blocked Endpoints

Management endpoints are intentionally blocked: `/api/pull`, `/api/delete`, `/api/create`, `/api/copy`, `/api/push`, `/api/blobs/*`, etc.

## GUI Features

- **Model selector** — loads from `/api/tags`
- **Web mode** — toggle web search before answering (or auto-fetch URLs in message)
- **JSON mode** — forces structured output via `format` (schema from settings)
- **Settings panel** — system prompt, temperature, context window, history turns, JSON schema
- **Streaming** — token-by-token with live timer, stop button
- **Metadata** — token counts, speed, total time, source links
- **Persisted config** — saved to `localStorage`

## Deployment (systemd)

```bash
# Install
sudo cp server.py index.html websearch.py /opt/llm-chat/
sudo cp llm-chat.service /etc/systemd/system/
sudo mkdir -p /etc/llm-chat.env  # optional: CHAT_PASSWORD, CHAT_API_KEYS, etc.

# Enable & start
sudo systemctl daemon-reload
sudo systemctl enable --now llm-chat
```

Service hardening included: `DynamicUser=yes`, `MemoryMax=100M`, `CPUQuota=25%`, `NoNewPrivileges=yes`, `ProtectSystem=strict`.

### Reverse Proxy (nginx example)

```nginx
server {
    listen 443 ssl http2;
    server_name chat.example.com;

    ssl_certificate /path/to/cert.pem;
    ssl_certificate_key /path/to/key.pem;

    location / {
        proxy_pass http://127.0.0.1:8090;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_read_timeout 900s;
        proxy_send_timeout 900s;
    }
}
```

## Web Search Internals

`websearch.py` provides:
- **Engines** (tried in order): SearXNG (if `SEARXNG_URL` set) → `ddgs` lib (if installed) → DuckDuckGo HTML → Bing HTML
- **Keyword extraction** — strips stopwords, adds current year for "recent" queries
- **Relevance filter** — drops results missing key terms
- **Page fetcher** — concurrent, strips scripts/styles/nav, keeps paragraphs ≥40 chars
- **SSRF protection** — `is_public_url()` resolves hostnames, rejects non-global IPs (RFC1918, loopback, link-local); redirect handler enforces same check

## Troubleshooting

| Issue | Cause / Fix |
|-------|-------------|
| `Connection refused` to Ollama | Check `OLLAMA_ADDR`/`OLLAMA_PORT`, ensure Ollama service running |
| `401 Unauthorized` | Missing/wrong `CHAT_PASSWORD` (GUI) or `CHAT_API_KEYS` (API) |
| Web search returns no results | Try setting `SEARXNG_URL` or `pip install ddgs`; check proxy (`HTTPS_PROXY`) |
| Model stays in RAM | Set `KEEP_ALIVE=5m` (native) or configure `OLLAMA_KEEP_ALIVE` in Ollama service (OpenAI) |
| Streaming cuts off | Increase proxy `proxy_read_timeout` / `proxy_send_timeout` to ≥900s |
| `413 Request too large` | Increase `MAX_BODY` in `server.py` (default 4 MB) |

## License

MIT — use freely.