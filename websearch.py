"""
websearch.py — pencarian & pembacaan halaman web untuk LLM Chat.
Hanya memakai standard library Python (tanpa pip install).

- Pencarian: DuckDuckGo versi HTML (tanpa API key).
  Jika paket `ddgs` terpasang di Python yang menjalankan server, paket itu dipakai otomatis.
- Pembacaan halaman: ambil HTML lalu buang menu/script/iklan, sisakan paragraf utama.
- Pengaman: hanya alamat internet publik yang boleh dibuka (termasuk setelah redirect),
  supaya LLM/halaman web tidak bisa memancing server membuka sistem internal kantor.
- Proxy kantor: jika perlu, set HTTPS_PROXY / HTTP_PROXY di environment service.
"""
import base64
import html as htmllib
import ipaddress
import os
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser

try:  # opsional, lebih tahan perubahan tampilan DuckDuckGo
    from ddgs import DDGS
except ImportError:
    DDGS = None

SEARXNG_URL = os.environ.get("SEARXNG_URL", "").rstrip("/")  # mis. http://127.0.0.1:8888
RESULTS = int(os.environ.get("WEB_RESULTS", "5"))
PAGES = int(os.environ.get("WEB_PAGES", "2"))
PAGE_CHARS = int(os.environ.get("WEB_PAGE_CHARS", "2500"))
TIMEOUT = int(os.environ.get("WEB_TIMEOUT", "12"))
MAX_HTML = 2_000_000
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
URL_RE = re.compile(r"https?://[^\s<>\"'()\[\]]+")


# ---------------- pengaman alamat ----------------
def is_public_url(url):
    try:
        p = urllib.parse.urlparse(url)
        if p.scheme not in ("http", "https") or not p.hostname:
            return False
        for info in socket.getaddrinfo(p.hostname, None):
            if not ipaddress.ip_address(info[4][0]).is_global:
                return False
        return True
    except (ValueError, OSError):
        return False


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not is_public_url(newurl):
            raise urllib.error.URLError("redirect ke alamat internal ditolak")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_SafeRedirect())  # ikut HTTPS_PROXY bila diset


def http_get(url, data=None):
    if not is_public_url(url):
        raise ValueError("alamat internal/tidak valid ditolak")
    req = urllib.request.Request(url, data=data, headers={
        "User-Agent": UA, "Accept-Language": "id,en;q=0.8", "Accept": "text/html,*/*;q=0.5"})
    with _opener.open(req, timeout=TIMEOUT) as r:
        ctype = r.headers.get("Content-Type", "")
        raw = r.read(MAX_HTML)
        charset = r.headers.get_content_charset() or "utf-8"
    return raw.decode(charset, errors="replace"), ctype


# ---------------- ekstraksi teks ----------------
class _Extractor(HTMLParser):
    SKIP = {"script", "style", "noscript", "nav", "header", "footer", "aside",
            "form", "svg", "button", "iframe", "select", "template"}
    BLOCK = {"p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "br",
             "section", "article", "td", "th", "blockquote", "pre", "dd", "dt"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.parts = []
        self.title = ""
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag == "title":
            self.in_title = True
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag == "title":
            self.in_title = False
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self.in_title:
            self.title += data
        elif not self.skip:
            self.parts.append(data)


def extract_text(page):
    ex = _Extractor()
    try:
        ex.feed(page)
    except Exception:
        pass
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in "".join(ex.parts).split("\n")]
    lines = [ln for ln in lines if ln]
    main = [ln for ln in lines if len(ln) >= 40]       # paragraf, bukan menu
    text = "\n".join(main if len(" ".join(main)) > 300 else lines)
    return ex.title.strip(), text


def fetch_page(url):
    """Kembalikan dict {url, title, text} atau {url, error}."""
    try:
        page, ctype = http_get(url)
        if "html" not in ctype and "text" not in ctype:
            return {"url": url, "error": f"bukan halaman teks ({ctype or 'tidak diketahui'})"}
        title, text = extract_text(page) if "html" in ctype else ("", page)
        if len(text) < 100:
            return {"url": url, "error": "isi halaman kosong / butuh login / berbasis JavaScript"}
        return {"url": url, "title": title or url, "text": text[:PAGE_CHARS]}
    except Exception as e:
        return {"url": url, "error": str(e)[:200]}


# ---------------- pencarian ----------------
def _strip_tags(s):
    return htmllib.unescape(re.sub(r"<[^>]+>", "", s)).strip()


def _ddg_html(query):
    body = urllib.parse.urlencode({"q": query, "kl": "id-id"}).encode()
    page, _ = http_get("https://html.duckduckgo.com/html/", data=body)
    out = []
    for block in page.split('result__body')[1:]:
        m = re.search(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
        if not m:
            continue
        href = htmllib.unescape(m.group(1))
        if "duckduckgo.com/l/?" in href:
            href = urllib.parse.parse_qs(urllib.parse.urlparse(href).query).get("uddg", [""])[0]
        if not href.startswith("http") or "duckduckgo.com/y.js" in href:
            continue  # iklan
        s = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', block, re.S)
        out.append({"title": _strip_tags(m.group(2)), "url": href,
                    "snippet": _strip_tags(s.group(1)) if s else ""})
        if len(out) >= RESULTS:
            break
    return out


def _bing_url(href):
    """Bing kadang membungkus tautan: bing.com/ck/a?...&u=a1<base64>."""
    if "bing.com/ck/a" not in href:
        return href
    u = urllib.parse.parse_qs(urllib.parse.urlparse(href).query).get("u", [""])[0]
    if u.startswith("a1"):
        u = u[2:]
        try:
            return base64.urlsafe_b64decode(u + "=" * (-len(u) % 4)).decode("utf-8", "replace")
        except Exception:
            return ""
    return u


def _bing_html(query):
    url = "https://www.bing.com/search?" + urllib.parse.urlencode(
        {"q": query, "setlang": "id", "cc": "ID", "mkt": "id-ID", "count": RESULTS + 3})
    page, _ = http_get(url)
    out = []
    for block in page.split('class="b_algo"')[1:]:
        m = re.search(r'<h2[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
        if not m:
            continue
        href = _bing_url(htmllib.unescape(m.group(1)))
        if not href.startswith("http"):
            continue
        s = re.search(r'<p[^>]*>(.*?)</p>', block, re.S)
        out.append({"title": _strip_tags(m.group(2)), "url": href,
                    "snippet": _strip_tags(s.group(1)) if s else ""})
        if len(out) >= RESULTS:
            break
    return out


def _searxng(query):
    """SearXNG self-hosted: mengembalikan JSON rapi dari banyak mesin pencari sekaligus.
    Catatan: alamat lokal SearXNG sengaja tidak melewati is_public_url (dikonfigurasi admin)."""
    url = f"{SEARXNG_URL}/search?" + urllib.parse.urlencode(
        {"q": query, "format": "json", "language": "id-ID", "safesearch": 1})
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=TIMEOUT + 8) as r:
        data = __import__("json").loads(r.read(MAX_HTML))
    return [{"title": x.get("title", ""), "url": x.get("url", ""), "snippet": x.get("content", "")}
            for x in data.get("results", [])[:RESULTS + 3]]


def _ddgs_lib(query):
    res = DDGS().text(query, region="id-id", max_results=RESULTS)
    return [{"title": r.get("title", ""), "url": r.get("href", ""),
             "snippet": r.get("body", "")} for r in res]


def search(query):
    """Coba beberapa mesin pencari berurutan.
    Kembalikan (hasil, catatan). Hasil = list {title, url, snippet}; catatan = penjelasan
    tiap mesin yang gagal/kosong (untuk ditampilkan & dicatat di log)."""
    engines = ([("SearXNG", _searxng)] if SEARXNG_URL else []) + \
              ([("ddgs", _ddgs_lib)] if DDGS is not None else []) + \
              [("DuckDuckGo", _ddg_html), ("Bing", _bing_html)]
    notes = []
    for name, fn in engines:
        try:
            raw = fn(query)
            if not raw:
                notes.append(f"{name}: 0 hasil (kemungkinan diblokir/captcha)")
                continue
            res = relevant(query, raw)
            if res:
                return res[:RESULTS], notes
            notes.append(f"{name}: {len(raw)} hasil tapi tidak relevan dengan kata kunci "
                         f"(kemungkinan mesin pencari menyajikan hasil acak ke bot)")
        except Exception as e:
            notes.append(f"{name}: {type(e).__name__}: {str(e)[:120]}")
    return [], notes


def fetch_many(urls):
    urls = [u for u in urls if u][:PAGES]
    with ThreadPoolExecutor(max_workers=max(1, len(urls))) as ex:
        return list(ex.map(fetch_page, urls))


_STOP = set("""
siapa apa apakah berapa bagaimana gimana kapan dimana mana mengapa kenapa manakah
tolong coba jelaskan sebutkan carikan cari berikan kasih beri tampilkan tunjukkan ceritakan
rangkum rangkumkan ringkas ringkaskan ringkasan rangkuman buat buatkan terangkan uraikan
bahas bahaskan analisis analisa review ulas ulaskan cek periksa lihat lihatkan
informasi info tentang mengenai soal terkait seputar perihal
yang adalah ialah itu ini tersebut saya aku kami kita kamu anda mau ingin tahu minta
dong ya kah sih deh nih lah pun saja aja juga dan atau dengan untuk dari ke di pada
what who whom which when where why how is are was were the a an of about please tell me
""".split())
_RECENT = {"terbaru", "terkini", "sekarang", "kini", "terupdate", "update", "latest", "current",
           "now", "today", "hariini", "saatini"}


def keywords(question, year=None):
    """Ubah kalimat tanya menjadi kata kunci pencarian.
    'siapa president indonesia terbaru?' -> 'president indonesia 2026'"""
    from datetime import date
    today = date.today()
    bulan = ["januari", "februari", "maret", "april", "mei", "juni", "juli", "agustus",
             "september", "oktober", "november", "desember"][today.month - 1]
    q = question.lower()
    q = re.sub(r"\bbulan (ini|sekarang)\b", f"{bulan} {year or today.year}", q)
    q = q.replace("hari ini", "hariini").replace("saat ini", "saatini")
    tokens = re.findall(r"[\w][\w.\-/]*", q)
    recent = any(t in _RECENT for t in tokens)
    kept = [t for t in tokens if t not in _STOP and t not in _RECENT]
    if recent and not any(re.fullmatch(r"(19|20)\d\d", t) for t in kept):
        kept.append(str(year or today.year))
    return " ".join(kept) if kept else question.strip()


_GENERIC = {"berita", "info", "data", "harga", "dunia", "indonesia", "terbaru", "hari", "bulan",
            "tahun", "news", "latest"}


def relevant(query, results):
    """Buang hasil yang tidak memuat satu pun kata penting dari kata kunci.
    Melindungi dari hasil 'acak' yang kadang disajikan mesin pencari ke bot."""
    words = [w for w in re.findall(r"\w+", query.lower())
             if len(w) >= 3 and not w.isdigit()]
    important = [w for w in words if w not in _GENERIC] or words
    if not important:
        return results
    keep = []
    for r in results:
        hay = f"{r.get('title', '')} {r.get('snippet', '')} {r.get('url', '')}".lower()
        if any(w in hay for w in important):
            keep.append(r)
    return keep


def find_urls(text):
    return [u.rstrip(".,;:!?") for u in URL_RE.findall(text or "")]
