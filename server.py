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

Konfigurasi lewat environment:
  CHAT_HOST       (default 0.0.0.0)
  CHAT_PORT       (default 8090)
  CHAT_USER       (default admin)
  CHAT_PASSWORD   (default kosong)  password GUI
  CHAT_API_KEYS   (default kosong)  daftar API key, pisahkan dengan koma
  DEFAULT_THINK   (default false)   nilai "think" untuk /api/chat & /api/generate
                                    bila request tidak menyebutkannya
  OLLAMA_ADDR     (default 127.0.0.1)
  OLLAMA_PORT     (default 11434)

Jika CHAT_PASSWORD dan CHAT_API_KEYS sama-sama kosong, semua akses terbuka
(hanya untuk uji coba).
"""
import base64
import hmac
import http.client
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HOST = os.environ.get("CHAT_HOST", "0.0.0.0")
PORT = int(os.environ.get("CHAT_PORT", "8090"))
USER = os.environ.get("CHAT_USER", "admin")
PASSWORD = os.environ.get("CHAT_PASSWORD", "")
API_KEYS = [k.strip() for k in os.environ.get("CHAT_API_KEYS", "").split(",") if k.strip()]
DEFAULT_THINK = os.environ.get("DEFAULT_THINK", "false").lower() in ("1", "true", "yes")
OLLAMA_ADDR = os.environ.get("OLLAMA_ADDR", "127.0.0.1")
OLLAMA_PORT = int(os.environ.get("OLLAMA_PORT", "11434"))
MAX_BODY = 4 * 1024 * 1024  # 4 MB per request

GET_ROUTES = {"/api/tags", "/api/version", "/v1/models"}
POST_ROUTES = {"/api/chat", "/api/generate", "/api/embed",
               "/v1/chat/completions", "/v1/completions", "/v1/embeddings"}
THINK_ROUTES = {"/api/chat", "/api/generate"}

INDEX = (Path(__file__).resolve().parent / "index.html").read_bytes()


def _match(secret, candidates):
    ok = False
    for c in candidates:
        ok |= hmac.compare_digest(secret.encode(), c.encode())
    return ok


class Handler(BaseHTTPRequestHandler):
    server_version = "LLMChat/1.1"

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

    def _proxy(self, method, path, body=None):
        conn = http.client.HTTPConnection(OLLAMA_ADDR, OLLAMA_PORT, timeout=900)
        headers_sent = False
        try:
            conn.request(method, path, body=body,
                         headers={"Content-Type": "application/json"} if body else {})
            resp = conn.getresponse()
            self.send_response(resp.status)
            self.send_header("Content-Type", resp.getheader("Content-Type", "application/json"))
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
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
            if not headers_sent:
                self._json_error(502, "Tidak bisa terhubung ke Ollama di %s:%d (%s)"
                                 % (OLLAMA_ADDR, OLLAMA_PORT, e))
        finally:
            conn.close()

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

        if path in THINK_ROUTES:
            try:
                data = json.loads(body)
                if isinstance(data, dict) and "think" not in data:
                    data["think"] = DEFAULT_THINK
                    body = json.dumps(data).encode()
            except ValueError:
                return self._json_error(400, "Body bukan JSON yang valid")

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
