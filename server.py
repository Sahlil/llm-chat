#!/usr/bin/env python3
"""
LLM Chat GUI + API gateway ringan untuk Ollama.
- Hanya memakai standard library Python (tanpa pip install).
- Menyajikan GUI (index.html) dan meneruskan (proxy) request ke Ollama,
  sehingga Ollama tetap aman di 127.0.0.1 dan tidak dibuka ke jaringan.
- GUI dilindungi password (HTTP Basic Auth) lewat CHAT_PASSWORD.
- API dilindungi API key (Authorization: Bearer <key>) lewat CHAT_API_KEYS.
- Hanya endpoint untuk inferensi yang dibuka. Endpoint pengelolaan model
  (pull, delete, create, copy, push) diblokir.

Endpoint yang tersedia:
  OpenAI-compatible : GET  /v1/models
                      POST /v1/chat/completions, /v1/completions, /v1/embeddings
  Ollama native     : GET  /api/tags, /api/version
                      POST /api/chat, /api/generate, /api/embed
  Chat + web        : POST /api/web-chat
                      Sama seperti /api/chat (format Ollama), tetapi server lebih dulu
                      mencari di web (atau membuka URL yang ada di pesan) lalu
                      menyisipkan hasilnya. Saat stream=true, sebelum jawaban dikirim
                      baris tambahan {"status": "..."} dan {"sources": [...]};
                      saat stream=false, respons berisi field "sources".

Konfigurasi lewat environment:
  CHAT_HOST       (default 0.0.0.0)
  CHAT_PORT       (default 8090)
  CHAT_USER       (default admin)
  CHAT_PASSWORD   (default kosong)  password GUI
  CHAT_API_KEYS   (default kosong)  daftar API key, pisahkan dengan koma
  DEFAULT_THINK   (default false)   nilai "think" untuk /api/chat & /api/generate
                                    bila request tidak menyebutkannya
  ALLOW_THINK     (default false)   false = mode "berpikir" SELALU dimatikan di semua
                                    endpoint (termasuk /v1 lewat reasoning_effort:"none"),
                                    walaupun klien memintanya. Sangat disarankan di CPU lemah.
  MAX_OUTPUT_TOKENS (default 1024)  batas panjang jawaban per request (0 = tanpa batas)
  KEEP_ALIVE      (default kosong)  mis. "5m": paksa model dilepas dari RAM setelah
                                    menganggur selama itu (endpoint /api/*). Endpoint
                                    /v1 memakai OLLAMA_KEEP_ALIVE di service Ollama.
  OLLAMA_ADDR     (default 127.0.0.1)
  OLLAMA_PORT     (default 11434)
  WEB_RESULTS / WEB_PAGES / WEB_PAGE_CHARS / WEB_TIMEOUT / WEB_NUM_CTX
                  (default 5 / 2 / 2500 / 12 / 8192)  pengaturan fitur web
  HTTPS_PROXY     isi bila server harus lewat proxy kantor untuk akses internet

Jika CHAT_PASSWORD dan CHAT_API_KEYS sama-sama kosong, semua akses terbuka
(hanya untuk uji coba).
"""
import base64
import hmac
import http.client
import json
import os
import sys
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import websearch

HOST = os.environ.get("CHAT_HOST", "0.0.0.0")
PORT = int(os.environ.get("CHAT_PORT", "8090"))
USER = os.environ.get("CHAT_USER", "admin")
PASSWORD = os.environ.get("CHAT_PASSWORD", "")
API_KEYS = [k.strip() for k in os.environ.get("CHAT_API_KEYS", "").split(",") if k.strip()]
DEFAULT_THINK = os.environ.get("DEFAULT_THINK", "false").lower() in ("1", "true", "yes")
KEEP_ALIVE = os.environ.get("KEEP_ALIVE", "").strip()
ALLOW_THINK = os.environ.get("ALLOW_THINK", "false").lower() in ("1", "true", "yes")
MAX_OUTPUT_TOKENS = int(os.environ.get("MAX_OUTPUT_TOKENS", "1024"))
OLLAMA_ADDR = os.environ.get("OLLAMA_ADDR", "127.0.0.1")
OLLAMA_PORT = int(os.environ.get("OLLAMA_PORT", "11434"))
MAX_BODY = 4 * 1024 * 1024  # 4 MB per request
WEB_NUM_CTX = int(os.environ.get("WEB_NUM_CTX", "8192"))
BULAN = ["Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli",
         "Agustus", "September", "Oktober", "November", "Desember"]

GET_ROUTES = {"/api/tags", "/api/version", "/v1/models"}
POST_ROUTES = {"/api/chat", "/api/generate", "/api/embed", "/api/web-chat",
               "/v1/chat/completions", "/v1/completions", "/v1/embeddings"}
THINK_ROUTES = {"/api/chat", "/api/generate"}
NATIVE_ROUTES = {"/api/chat", "/api/generate", "/api/embed"}
OPENAI_GEN_ROUTES = {"/v1/chat/completions", "/v1/completions"}


def apply_limits(path, data):
    """Matikan thinking & batasi panjang jawaban sesuai konfigurasi server."""
    if path in THINK_ROUTES or path == "/api/web-chat":
        if not ALLOW_THINK:
            data["think"] = False
        elif "think" not in data:
            data["think"] = DEFAULT_THINK
        if MAX_OUTPUT_TOKENS:
            opts = data.get("options") if isinstance(data.get("options"), dict) else {}
            n = opts.get("num_predict")
            if not isinstance(n, int) or n <= 0 or n > MAX_OUTPUT_TOKENS:
                opts["num_predict"] = MAX_OUTPUT_TOKENS
            data["options"] = opts
    elif path in OPENAI_GEN_ROUTES:
        if not ALLOW_THINK:
            data.pop("reasoning", None)
            data.pop("think", None)
            data["reasoning_effort"] = "none"
        elif not any(k in data for k in ("reasoning_effort", "reasoning", "think")):
            data["reasoning_effort"] = "high" if DEFAULT_THINK else "none"
        if MAX_OUTPUT_TOKENS:
            for k in ("max_tokens", "max_completion_tokens"):
                n = data.get(k)
                if isinstance(n, int) and n > MAX_OUTPUT_TOKENS:
                    data[k] = MAX_OUTPUT_TOKENS
            if not isinstance(data.get("max_tokens"), int) and not isinstance(data.get("max_completion_tokens"), int):
                data["max_tokens"] = MAX_OUTPUT_TOKENS
    return data

INDEX = (Path(__file__).resolve().parent / "index.html").read_bytes()


def _match(secret, candidates):
    ok = False
    for c in candidates:
        ok |= hmac.compare_digest(secret.encode(), c.encode())
    return ok


class Handler(BaseHTTPRequestHandler):
    server_version = "LLMChat/1.3"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    # ---------- auth ----------
    def _auth(self):
        """Kembalikan nama pemakai ('gui', 'key#N', 'open') atau None bila ditolak."""
        if not PASSWORD and not API_KEYS:
            return "open"
        header = self.headers.get("Authorization", "")
        if header.startswith("Bearer ") and API_KEYS:
            token = header[7:].strip()
            for i, k in enumerate(API_KEYS, 1):
                if _match(token, [k]):
                    return f"key#{i}"
            return None
        if header.startswith("Basic ") and PASSWORD:
            try:
                user, _, pwd = base64.b64decode(header[6:]).decode("utf-8").partition(":")
            except Exception:
                return None
            if hmac.compare_digest(user.encode(), USER.encode()) and \
               hmac.compare_digest(pwd.encode(), PASSWORD.encode()):
                return "gui"
        return None

    def _deny(self, api):
        if api:
            msg = b'{"error": {"message": "API key tidak valid atau tidak ada", "type": "invalid_request_error", "code": "invalid_api_key"}}'
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(msg)))
            self.end_headers()
            self.wfile.write(msg)
        else:
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="LLM Chat", charset="UTF-8"')
            self.send_header("Content-Length", "0")
            self.end_headers()

    # ---------- helpers ----------
    def _send(self, code, data, ctype="text/plain; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def _json_error(self, code, message):
        self._send(code, json.dumps({"error": {"message": message}}).encode(), "application/json")

    def _start_stream(self, status=200, ctype="application/x-ndjson"):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()

    def _emit(self, obj):
        self.wfile.write((json.dumps(obj, ensure_ascii=False) + "\n").encode())
        self.wfile.flush()

    def _proxy(self, method, path, body=None, headers_sent=False):
        conn = http.client.HTTPConnection(OLLAMA_ADDR, OLLAMA_PORT, timeout=900)
        try:
            conn.request(method, path, body=body,
                         headers={"Content-Type": "application/json"} if body else {})
            resp = conn.getresponse()
            if not headers_sent:
                self._start_stream(resp.status, resp.getheader("Content-Type", "application/json"))
                headers_sent = True
            # Teruskan potongan demi potongan supaya streaming tetap mengalir
            while True:
                chunk = resp.read1(8192)
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            # Klien memutus koneksi -> koneksi ke Ollama ditutup -> Ollama berhenti menghitung
            pass
        except OSError as e:
            msg = "Tidak bisa terhubung ke Ollama di %s:%d (%s)" % (OLLAMA_ADDR, OLLAMA_PORT, e)
            if not headers_sent:
                self._json_error(502, msg)
            else:
                try:
                    self._emit({"error": msg})
                except OSError:
                    pass
        finally:
            conn.close()

    def _ollama_json(self, payload, timeout=300):
        """Panggil Ollama tanpa streaming, kembalikan dict."""
        conn = http.client.HTTPConnection(OLLAMA_ADDR, OLLAMA_PORT, timeout=timeout)
        try:
            conn.request("POST", "/api/chat", body=json.dumps(payload).encode(),
                         headers={"Content-Type": "application/json"})
            return json.loads(conn.getresponse().read())
        finally:
            conn.close()

    # ---------- fitur web ----------
    def _search_query(self, model, messages, question):
        """Pertanyaan lanjutan ("kalau bulan lalu?") diubah jadi kata kunci pencarian utuh."""
        if sum(1 for m in messages if m.get("role") == "user") < 2:
            return websearch.keywords(question)
        convo = "\n".join(f"{m['role']}: {str(m.get('content', ''))[:400]}"
                          for m in messages[-6:] if m.get("role") in ("user", "assistant"))
        try:
            payload = {
                "model": model, "stream": False, "think": False,
                "options": {"temperature": 0, "num_ctx": 4096},
                "format": {"type": "object", "properties": {"query": {"type": "string"}},
                           "required": ["query"]},
                "messages": [{"role": "user", "content":
                              "Buat satu kata kunci pencarian web (maks 10 kata) untuk menjawab "
                              "pertanyaan terakhir pada percakapan berikut.\n\n" + convo}],
            }
            if KEEP_ALIVE:
                payload["keep_alive"] = KEEP_ALIVE
            r = self._ollama_json(payload, timeout=120)
            q = json.loads(r["message"]["content"]).get("query", "").strip()
            return websearch.keywords(q or question)
        except Exception:
            return websearch.keywords(question)

    def _web_chat(self, data):
        stream = data.get("stream", True)
        msgs = data.get("messages")
        if not isinstance(msgs, list):
            return self._json_error(400, "Field 'messages' wajib berupa list")
        idx = next((i for i in range(len(msgs) - 1, -1, -1)
                    if isinstance(msgs[i], dict) and msgs[i].get("role") == "user"), None)
        if idx is None:
            return self._json_error(400, "Tidak ada pesan user")
        question = str(msgs[idx].get("content", ""))

        if stream:
            self._start_stream()
        emit = self._emit if stream else (lambda obj: None)
        blocks, sources, web_error = [], [], ""
        try:
            urls = websearch.find_urls(question)
            if urls:
                emit({"status": "Membuka tautan di pesan…"})
                pages, snippets = websearch.fetch_many(urls), []
            else:
                query = self._search_query(data.get("model"), msgs, question)
                emit({"status": f"Mencari di web: {query}"})
                results, notes = websearch.search(query)
                for n in notes:
                    sys.stderr.write(f"[web] {n}\n")
                if not results:
                    web_error = "Pencarian tidak menghasilkan apa pun — " + "; ".join(notes)
                emit({"status": f"Membaca {min(len(results), websearch.PAGES)} halaman…"})
                pages = websearch.fetch_many([r["url"] for r in results])
                read = {p["url"] for p in pages if "text" in p}
                snippets = [r for r in results if r["url"] not in read]
            for p in pages:
                if "error" in p:
                    sys.stderr.write(f"[web] gagal baca {p['url']}: {p['error']}\n")
                if "text" in p:
                    blocks.append(f"[Halaman] {p['title']}\nURL: {p['url']}\n{p['text']}")
                    sources.append({"title": p["title"], "url": p["url"]})
            for r in snippets:
                if r.get("snippet"):
                    blocks.append(f"[Cuplikan] {r['title']}\nURL: {r['url']}\n{r['snippet']}")
                    sources.append({"title": r["title"], "url": r["url"]})
        except Exception as e:
            web_error = f"Penelusuran web gagal: {type(e).__name__}: {str(e)[:150]}"
        if web_error:
            sys.stderr.write(f"[web] {web_error}\n")
        sys.stderr.write(f"[web] {len(blocks)} blok konteks, {len(sources)} sumber\n")

        emit({"sources": sources, "web_error": web_error})
        emit({"status": "Model membaca hasil penelusuran…"})

        d = date.today()
        web = "\n\n---\n\n".join(blocks) if blocks else "(tidak ada hasil yang bisa dibaca)"
        msgs[idx] = dict(msgs[idx], content=(
            f"Hari ini tanggal {d.day} {BULAN[d.month - 1]} {d.year}.\n"
            "Berikut hasil penelusuran web. Jawab pertanyaan di bawah HANYA berdasarkan informasi "
            "ini; jika tidak ada, katakan informasinya tidak ditemukan — jangan mengarang. "
            "Tulis angka dan tanggal persis seperti di sumber. Akhiri dengan 'Sumber:' berisi URL "
            "yang dipakai.\n\n" + web + f"\n\n---\n\nPertanyaan: {question}"))
        data["messages"] = msgs
        apply_limits("/api/web-chat", data)
        if KEEP_ALIVE:
            data["keep_alive"] = KEEP_ALIVE
        opts = data.get("options") if isinstance(data.get("options"), dict) else {}
        opts["num_ctx"] = max(int(opts.get("num_ctx") or 0), WEB_NUM_CTX)
        data["options"] = opts

        if stream:
            return self._proxy("POST", "/api/chat", json.dumps(data).encode(), headers_sent=True)
        try:
            r = self._ollama_json(dict(data, stream=False), timeout=900)
        except OSError as e:
            return self._json_error(502, f"Tidak bisa terhubung ke Ollama ({e})")
        r["sources"] = sources
        r["web_error"] = web_error
        self._send(200, json.dumps(r, ensure_ascii=False).encode(), "application/json")

    # ---------- routes ----------
    def do_GET(self):
        path = self.path.split("?", 1)[0]
        is_api = path != "/" and path != "/index.html"
        if not self._auth():
            return self._deny(is_api)
        if not is_api:
            self._send(200, INDEX, "text/html; charset=utf-8")
        elif path in GET_ROUTES:
            self._proxy("GET", path)
        else:
            self._json_error(404, "Endpoint tidak tersedia")

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        who = self._auth()
        if not who:
            return self._deny(True)
        if path not in POST_ROUTES:
            return self._json_error(404, "Endpoint tidak tersedia")
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_BODY:
            return self._json_error(413, "Request kosong atau terlalu besar")
        body = self.rfile.read(length)
        sys.stderr.write(f"{self.address_string()} - masuk {path} ({who}, {length} byte)\n")

        if path == "/api/web-chat":
            try:
                data = json.loads(body)
                assert isinstance(data, dict)
            except (ValueError, AssertionError):
                return self._json_error(400, "Body bukan JSON yang valid")
            try:
                return self._web_chat(data)
            except (BrokenPipeError, ConnectionResetError):
                return

        if path in NATIVE_ROUTES or path in OPENAI_GEN_ROUTES:
            try:
                data = json.loads(body)
            except ValueError:
                return self._json_error(400, "Body bukan JSON yang valid")
            if isinstance(data, dict):
                apply_limits(path, data)
                # Paksa batas waktu menganggur, supaya klien tidak bisa menahan model
                # di RAM selamanya (mis. keep_alive: -1)
                if KEEP_ALIVE and path in NATIVE_ROUTES:
                    data["keep_alive"] = KEEP_ALIVE
                body = json.dumps(data).encode()

        self._proxy("POST", path, body)


def main():
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    srv.daemon_threads = True
    gui = "dengan password" if PASSWORD else "TANPA password"
    api = f"{len(API_KEYS)} API key" if API_KEYS else "TANPA API key"
    print(f"LLM Chat jalan di http://{HOST}:{PORT} (GUI {gui}, API {api}) "
          f"-> Ollama {OLLAMA_ADDR}:{OLLAMA_PORT}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
