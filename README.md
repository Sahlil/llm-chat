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

## API Usage Guide

### Authentication

All API endpoints (both `/v1/` and `/api/`) require a Bearer token from `CHAT_API_KEYS`.

```bash
# Set multiple keys (comma-separated)
export CHAT_API_KEYS="sk-prod-key,sk-dev-key,sk-test-key"
```

**Header format:**
```http
Authorization: Bearer sk-prod-key
Content-Type: application/json
```

The GUI uses HTTP Basic Auth (`admin` / `CHAT_PASSWORD`), separate from API keys.

---

### OpenAI-Compatible Endpoints (`/v1/`)

#### List Models — `GET /v1/models`

```bash
curl -H "Authorization: Bearer sk-prod-key" \
     http://localhost:8090/v1/models
```

**Response:**
```json
{
  "object": "list",
  "data": [
    {"id": "llama3.1:8b", "object": "model", "owned_by": "ollama"},
    {"id": "qwen2.5:7b", "object": "model", "owned_by": "ollama"}
  ]
}
```

#### Chat Completion — `POST /v1/chat/completions`

**Non-streaming:**
```bash
curl -X POST http://localhost:8090/v1/chat/completions \
  -H "Authorization: Bearer sk-prod-key" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "llama3.1:8b",
    "messages": [
      {"role": "system", "content": "You are a helpful assistant."},
      {"role": "user", "content": "Explain quantum computing in one paragraph."}
    ],
    "temperature": 0.7,
    "max_tokens": 512,
    "stream": false
  }'
```

**Response:**
```json
{
  "id": "chatcmpl-abc123",
  "object": "chat.completion",
  "created": 1700000000,
  "model": "llama3.1:8b",
  "choices": [{
    "index": 0,
    "message": {
      "role": "assistant",
      "content": "Quantum computing leverages quantum mechanics..."
    },
    "finish_reason": "stop"
  }],
  "usage": {
    "prompt_tokens": 45,
    "completion_tokens": 128,
    "total_tokens": 173
  }
}
```

**Streaming (SSE):**
```bash
curl -X POST http://localhost:8090/v1/chat/completions \
  -H "Authorization: Bearer sk-prod-key" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "llama3.1:8b",
    "messages": [{"role": "user", "content": "Write a haiku about coding"}],
    "stream": true
  }' --no-buffer
```

**Streaming response (each line is a JSON object):**
```
data: {"id":"chatcmpl-xyz","object":"chat.completion.chunk","created":1700000000,"model":"llama3.1:8b","choices":[{"index":0,"delta":{"role":"assistant","content":"Code"},"finish_reason":null}]}

data: {"id":"chatcmpl-xyz","object":"chat.completion.chunk","created":1700000000,"model":"llama3.1:8b","choices":[{"index":0,"delta":{"content":" flows"},"finish_reason":null}]}

data: {"id":"chatcmpl-xyz","object":"chat.completion.chunk","created":1700000000,"model":"llama3.1:8b","choices":[{"index":0,"delta":{"content":" like"},"finish_reason":null}]}

data: {"id":"chatcmpl-xyz","object":"chat.completion.chunk","created":1700000000,"model":"llama3.1:8b","choices":[{"index":0,"delta":{"content":" water"},"finish_reason":"stop"}]}

data: [DONE]
```

#### Legacy Completion — `POST /v1/completions`

```bash
curl -X POST http://localhost:8090/v1/completions \
  -H "Authorization: Bearer sk-prod-key" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "llama3.1:8b",
    "prompt": "The capital of France is",
    "max_tokens": 50,
    "temperature": 0.5
  }'
```

#### Embeddings — `POST /v1/embeddings`

```bash
curl -X POST http://localhost:8090/v1/embeddings \
  -H "Authorization: Bearer sk-prod-key" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "nomic-embed-text",
    "input": ["Hello world", "Another sentence"]
  }'
```

**Response:**
```json
{
  "object": "list",
  "data": [
    {"object": "embedding", "index": 0, "embedding": [0.1, -0.3, ...]},
    {"object": "embedding", "index": 1, "embedding": [0.2, 0.1, ...]}
  ],
  "model": "nomic-embed-text",
  "usage": {"prompt_tokens": 10, "total_tokens": 10}
}
```

---

### Ollama Native Endpoints (`/api/`)

These match Ollama's API exactly (proxied with auth).

#### List Models — `GET /api/tags`

```bash
curl -H "Authorization: Bearer sk-prod-key" \
     http://localhost:8090/api/tags
```

**Response:**
```json
{
  "models": [
    {"name": "llama3.1:8b", "size": 4700000000, "digest": "sha256:...", "details": {...}},
    {"name": "qwen2.5:7b", "size": 4200000000, "digest": "sha256:...", "details": {...}}
  ]
}
```

#### Version — `GET /api/version`

```bash
curl -H "Authorization: Bearer sk-prod-key" \
     http://localhost:8090/api/version
```

**Response:** `{"version":"0.3.14"}`

#### Chat — `POST /api/chat`

**Non-streaming:**
```bash
curl -X POST http://localhost:8090/api/chat \
  -H "Authorization: Bearer sk-prod-key" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "llama3.1:8b",
    "messages": [
      {"role": "system", "content": "Be concise."},
      {"role": "user", "content": "What is 2+2?"}
    ],
    "stream": false,
    "options": {
      "temperature": 0.7,
      "num_predict": 256,
      "num_ctx": 4096
    }
  }'
```

**Response:**
```json
{
  "model": "llama3.1:8b",
  "created_at": "2024-01-15T10:30:00Z",
  "message": {"role": "assistant", "content": "2+2 = 4."},
  "done": true,
  "done_reason": "stop",
  "total_duration": 123456789,
  "load_duration": 12345678,
  "prompt_eval_count": 25,
  "prompt_eval_duration": 12345678,
  "eval_count": 10,
  "eval_duration": 12345678
}
```

**Streaming (NDJSON — one JSON per line):**
```bash
curl -X POST http://localhost:8090/api/chat \
  -H "Authorization: Bearer sk-prod-key" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "llama3.1:8b",
    "messages": [{"role": "user", "content": "Count to 5"}],
    "stream": true
  }' --no-buffer
```

**Streaming response:**
```
{"model":"llama3.1:8b","created_at":"...","message":{"role":"assistant","content":"1"},"done":false}
{"model":"llama3.1:8b","created_at":"...","message":{"role":"assistant","content":" 2"},"done":false}
{"model":"llama3.1:8b","created_at":"...","message":{"role":"assistant","content":" 3"},"done":false}
{"model":"llama3.1:8b","created_at":"...","message":{"role":"assistant","content":" 4"},"done":false}
{"model":"llama3.1:8b","created_at":"...","message":{"role":"assistant","content":" 5"},"done":true,"total_duration":...,"eval_count":...}
```

#### Generate — `POST /api/generate`

Single-turn completion (no message history).

```bash
curl -X POST http://localhost:8090/api/generate \
  -H "Authorization: Bearer sk-prod-key" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "llama3.1:8b",
    "prompt": "Complete: The quick brown fox",
    "stream": false,
    "options": {"temperature": 0.8, "num_predict": 100}
  }'
```

**Response:** Same structure as `/api/chat` but without `message.role`.

#### Embeddings — `POST /api/embed`

```bash
curl -X POST http://localhost:8090/api/embed \
  -H "Authorization: Bearer sk-prod-key" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "nomic-embed-text",
    "input": "Single string or array of strings"
  }'
```

**Response:**
```json
{"embeddings": [[0.1, -0.3, ...], [0.2, 0.1, ...]]}
```

---

### Web-Augmented Chat — `POST /api/web-chat`

Combines web search + LLM. Accepts same payload as `/api/chat` plus optional `web_search` toggle.

**Auto-search (no URLs in message):**
```bash
curl -X POST http://localhost:8090/api/web-chat \
  -H "Authorization: Bearer sk-prod-key" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "llama3.1:8b",
    "messages": [{"role": "user", "content": "Latest news on AI regulation in EU"}],
    "stream": true
  }' --no-buffer
```

**URL extraction (URLs in last user message):**
```bash
curl -X POST http://localhost:8090/api/web-chat \
  -H "Authorization: Bearer sk-prod-key" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "llama3.1:8b",
    "messages": [{"role": "user", "content": "Summarize: https://example.com/article"}],
    "stream": false
  }'
```

**Disable web search explicitly:**
```json
{
  "model": "llama3.1:8b",
  "messages": [...],
  "web_search": false
}
```

**Streaming response format (NDJSON):**
```
{"status": "Mencari di web: AI regulation EU"}
{"sources": [{"title": "EU AI Act passes", "url": "https://..."}, {"title": "New guidelines", "url": "https://..."}], "web_error": ""}
{"message": {"content": "The EU"}, "done": false}
{"message": {"content": " AI Act"}, "done": false}
{"message": {"content": " is the first"}, "done": true, "eval_count": 256, "total_duration": 123456789, "sources": [...]}
```

**Non-streaming response:**
```json
{
  "model": "llama3.1:8b",
  "message": {"role": "assistant", "content": "Full response with citations [1][2]"},
  "done": true,
  "sources": [
    {"title": "EU AI Act passes", "url": "https://..."},
    {"title": "New guidelines", "url": "https://..."}
  ],
  "web_error": "",
  "eval_count": 256,
  "total_duration": 123456789
}
```

---

### Python Client Examples

#### Minimal wrapper
```python
import requests
import json

class LLMChatClient:
    def __init__(self, base_url="http://localhost:8090", api_key="sk-prod-key"):
        self.base_url = base_url.rstrip("/")
        self.headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json"
        }

    def chat(self, model, messages, stream=False, **kwargs):
        url = f"{self.base_url}/v1/chat/completions"
        payload = {"model": model, "messages": messages, "stream": stream, **kwargs}
        resp = requests.post(url, headers=self.headers, json=payload, stream=stream)
        resp.raise_for_status()
        if stream:
            for line in resp.iter_lines():
                if line:
                    yield line.decode().removeprefix("data: ")
        else:
            return resp.json()

    def web_chat(self, model, messages, stream=False, **kwargs):
        url = f"{self.base_url}/api/web-chat"
        payload = {"model": model, "messages": messages, "stream": stream, **kwargs}
        resp = requests.post(url, headers=self.headers, json=payload, stream=stream)
        resp.raise_for_status()
        if stream:
            for line in resp.iter_lines():
                if line:
                    yield json.loads(line)
        else:
            return resp.json()

# Usage
client = LLMChatClient(api_key="sk-prod-key")

# Simple chat
resp = client.chat("llama3.1:8b", [
    {"role": "user", "content": "Hello!"}
])
print(resp["choices"][0]["message"]["content"])

# Streaming
for chunk in client.chat("llama3.1:8b", [{"role": "user", "content": "Count to 3"}], stream=True):
    if chunk != "[DONE]":
        data = json.loads(chunk)
        if "content" in data["choices"][0]["delta"]:
            print(data["choices"][0]["delta"]["content"], end="", flush=True)

# Web-augmented
for event in client.web_chat("llama3.1:8b", [
    {"role": "user", "content": "Current Bitcoin price"}
], stream=True):
    if "status" in event:
        print(f"[status] {event['status']}")
    elif "sources" in event:
        print(f"[sources] {event['sources']}")
    elif "message" in event:
        if event["message"].get("content"):
            print(event["message"]["content"], end="", flush=True)
```

#### Async streaming with `httpx`
```python
import httpx
import json

async def stream_chat(client, model, messages):
    async with client.stream("POST", "/v1/chat/completions", json={
        "model": model, "messages": messages, "stream": True
    }) as resp:
        async for line in resp.aiter_lines():
            if line.startswith("data: "):
                data = line[6:]
                if data == "[DONE]":
                    break
                yield json.loads(data)

# Usage
async with httpx.AsyncClient(
    base_url="http://localhost:8090",
    headers={"Authorization": "Bearer sk-prod-key"},
    timeout=60.0
) as client:
    async for chunk in stream_chat(client, "llama3.1:8b", [
        {"role": "user", "content": "Write a short poem"}
    ]):
        delta = chunk["choices"][0]["delta"]
        if "content" in delta:
            print(delta["content"], end="", flush=True)
```

---

### JavaScript / TypeScript (fetch)

```javascript
async function* streamChat(baseUrl, apiKey, model, messages) {
  const resp = await fetch(`${baseUrl}/v1/chat/completions`, {
    method: "POST",
    headers: {
      "Authorization": `Bearer ${apiKey}`,
      "Content-Type": "application/json"
    },
    body: JSON.stringify({ model, messages, stream: true })
  });

  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split("\n");
    buffer = lines.pop() || "";
    for (const line of lines) {
      if (line.startsWith("data: ")) {
        const data = line.slice(6);
        if (data === "[DONE]") return;
        yield JSON.parse(data);
      }
    }
  }
}

// Usage
for await (const chunk of streamChat(
  "http://localhost:8090", "sk-prod-key", "llama3.1:8b",
  [{ role: "user", content: "Hello!" }]
)) {
  const content = chunk.choices[0].delta?.content;
  if (content) process.stdout.write(content);
}
```

---

### Common Parameters

| Parameter | OpenAI (`/v1`) | Ollama (`/api`) | Description |
|-----------|----------------|-----------------|-------------|
| `model` | Required | Required | Model name from `/v1/models` or `/api/tags` |
| `messages` | Required | Required | Array of `{role, content}` (chat) |
| `prompt` | `/v1/completions` | `/api/generate` | Single string (completion) |
| `stream` | Boolean | Boolean | Enable NDJSON/SSE streaming |
| `temperature` | Number | `options.temperature` | Sampling temperature (0–2) |
| `max_tokens` / `num_predict` | Integer | `options.num_predict` | Max output tokens (0 = unlimited, capped by `MAX_OUTPUT_TOKENS`) |
| `top_p` | Number | `options.top_p` | Nucleus sampling |
| `stop` | String/Array | `options.stop` | Stop sequences |
| `think` | N/A | Boolean | Enable reasoning (if `ALLOW_THINK=true`) |
| `format` | N/A | JSON schema | Force structured output |

---

### Error Responses

All endpoints return standard HTTP codes with JSON body:

```json
// 401 Unauthorized
{"error": {"message": "Invalid API key", "type": "auth_error", "code": 401}}

// 400 Bad Request
{"error": {"message": "Model not found: unknown-model", "type": "invalid_request_error", "code": 400}}

// 413 Payload Too Large
{"error": {"message": "Request body exceeds 4 MB limit", "type": "request_too_large", "code": 413}}

// 502 Bad Gateway (Ollama unreachable)
{"error": {"message": "Connection refused to Ollama at 127.0.0.1:11434", "type": "upstream_error", "code": 502}}

// 504 Gateway Timeout
{"error": {"message": "Upstream timeout", "type": "timeout", "code": 504}}
```

---

### Rate Limits & Best Practices

- No built-in rate limiting — enforce at reverse proxy (nginx `limit_req_zone`)
- Reuse HTTP connections (keep-alive) for streaming
- Set `proxy_read_timeout` ≥ 900s in nginx for long generations
- Use `MAX_OUTPUT_TOKENS` env var to cap costs
- For production, always set `CHAT_API_KEYS` and run behind TLS

---

### Complete cURL Cheatsheet

```bash
# Set these once
export API="http://localhost:8090"
export KEY="sk-prod-key"
export HDR=(-H "Authorization: Bearer $KEY" -H "Content-Type: application/json")

# List models (OpenAI)
curl "${HDR[@]}" "$API/v1/models"

# List models (Ollama)
curl "${HDR[@]}" "$API/api/tags"

# Chat (non-stream)
curl -X POST "${HDR[@]}" "$API/v1/chat/completions" -d @- <<'EOF'
{"model":"llama3.1:8b","messages":[{"role":"user","content":"Hi"}],"stream":false}
EOF

# Chat (stream)
curl -X POST "${HDR[@]}" "$API/v1/chat/completions" --no-buffer -d @- <<'EOF'
{"model":"llama3.1:8b","messages":[{"role":"user","content":"Count to 5"}],"stream":true}
EOF

# Ollama native chat (stream)
curl -X POST "${HDR[@]}" "$API/api/chat" --no-buffer -d @- <<'EOF'
{"model":"llama3.1:8b","messages":[{"role":"user","content":"Hi"}],"stream":true}
EOF

# Web chat (stream)
curl -X POST "${HDR[@]}" "$API/api/web-chat" --no-buffer -d @- <<'EOF'
{"model":"llama3.1:8b","messages":[{"role":"user","content":"Latest Rust version"}],"stream":true}
EOF

# Embeddings
curl -X POST "${HDR[@]}" "$API/v1/embeddings" -d @- <<'EOF'
{"model":"nomic-embed-text","input":["text one","text two"]}
EOF
```

---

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