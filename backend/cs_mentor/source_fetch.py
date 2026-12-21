"""SSRF-safe source fetching, text extraction (HTML / PDF / plain) and chunking.

Used by the per-unit research pipeline (NotebookLM-style sources). Network access
happens ONLY here in backend code — the sandboxed `agy acp` workers never get
file / shell / URL-read permissions (they only emit candidate URLs as text).

Safety:
  * only http / https, default ports 80/443 (plus explicit https 8443)
  * every hop (incl. redirects) DNS-resolved and rejected unless all IPs are global
  * hard caps on redirects, bytes, time, pages and chunks
  * extracted text is treated purely as untrusted reference DATA
"""

from __future__ import annotations

import asyncio
import io
import ipaddress
import re
import shutil
import socket
import subprocess
import tempfile
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

MAX_REDIRECTS = 6
MAX_BYTES = 40 * 1024 * 1024
FETCH_TIMEOUT_SEC = 20.0
MAX_TEXT_CHARS = 200_000
MAX_PDF_TEXT_CHARS = 4_000_000
MAX_CHUNKS = 90
CHUNK_TARGET_CHARS = 1100
MAX_PDF_PAGES_AUTO = 1500
MAX_PDF_PAGES_UPLOAD = 3000

USER_AGENT = "CSLearningMentor/1.0 (+https://shao-mentor.duckdns.org)"


class FetchError(RuntimeError):
    def __init__(self, message: str, final_url: str = "", *, blocked: bool = False) -> None:
        super().__init__(message)
        self.final_url = final_url
        self.blocked = blocked  # site refuses automated access: never retried or worked around


BLOCKED_STATUS = {401, 403, 407, 429, 451}


# ---------------------------------------------------------------- authority tiers
TIER_LABELS = {1: "官方/一手", 2: "學術/百科", 3: "技術文章", 4: "社群/論壇"}

DEFAULT_TIER = 3  # authority is judged per source by the research agent, not by domain lists


def display_domain(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


# ---------------------------------------------------------------- SSRF guard
def _ip_is_public(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped:  # type: ignore[union-attr]
        ip = ip.ipv4_mapped  # type: ignore[union-attr]
    return bool(ip.is_global) and not ip.is_multicast


async def assert_public_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise FetchError(f"不支援的網址協定：{parsed.scheme or '(空)'}")
    host = parsed.hostname
    if not host:
        raise FetchError("網址缺少主機名稱")
    if parsed.username or parsed.password:
        raise FetchError("網址不可夾帶帳密")
    port = parsed.port
    if port not in (None, 80, 443, 8443):
        raise FetchError(f"不允許的連接埠：{port}")
    low = host.lower().rstrip(".")
    if low in ("localhost",) or low.endswith(".local") or low.endswith(".internal") or low.endswith(".ts.net"):
        raise FetchError("禁止存取內部主機")
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(low, port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise FetchError(f"DNS 解析失敗：{low}") from exc
    addrs = {info[4][0] for info in infos}
    if not addrs or not all(_ip_is_public(a) for a in addrs):
        raise FetchError("目標解析到非公開位址，已拒絕")


@dataclass
class FetchedDoc:
    url: str
    final_url: str
    content_type: str
    title: str
    text: str
    kind: str  # 'web' | 'pdf' | 'text'
    meta: dict[str, Any] = field(default_factory=dict)


async def fetch_url(url: str, *, max_pdf_pages: int = MAX_PDF_PAGES_AUTO) -> FetchedDoc:
    """Fetch a public URL with manual, per-hop validated redirects and size caps."""
    current = url.strip()
    try:
        doc = await _fetch_url_inner(current, max_pdf_pages=max_pdf_pages)
        doc.meta.pop("_html", None)
        doc.meta.pop("_doc_links", None)
        return doc
    except FetchError:
        raise
    except httpx.HTTPError as exc:
        raise FetchError(f"連線失敗：{type(exc).__name__}") from exc


_CLIENT_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/pdf,text/plain;q=0.9,*/*;q=0.5",
    "Accept-Language": "en,zh-TW;q=0.8,zh;q=0.6",
}


def _new_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        follow_redirects=False,
        timeout=httpx.Timeout(FETCH_TIMEOUT_SEC, connect=10.0),
        headers=_CLIENT_HEADERS,
        trust_env=False,
    )


async def _get_bytes(client: httpx.AsyncClient, url: str) -> tuple[str, str, bytes]:
    """GET with per-hop SSRF validation + size cap. Returns (final_url, content_type, raw)."""
    current = url
    for _hop in range(MAX_REDIRECTS + 1):
        await assert_public_url(current)
        async with client.stream("GET", current) as resp:
            if resp.status_code in (301, 302, 303, 307, 308):
                loc = resp.headers.get("location")
                if not loc:
                    raise FetchError(f"轉址缺少 Location（HTTP {resp.status_code}）")
                current = urljoin(current, loc)
                continue
            if resp.status_code in BLOCKED_STATUS:
                raise FetchError(
                    f"HTTP {resp.status_code}：網站拒絕自動化讀取或需要登入（不會嘗試繞過）",
                    final_url=current,
                    blocked=True,
                )
            if resp.status_code >= 400:
                raise FetchError(f"HTTP {resp.status_code}", final_url=current)
            ctype = (resp.headers.get("content-type") or "").lower()
            try:
                declared = int(resp.headers.get("content-length") or 0)
            except ValueError:
                declared = 0
            if declared > MAX_BYTES:  # fail fast instead of streaming 40MB first
                raise FetchError("檔案過大（超過 40MB）", final_url=current)
            buf = bytearray()
            async for part in resp.aiter_bytes():
                buf.extend(part)
                if len(buf) > MAX_BYTES:
                    raise FetchError("檔案過大（超過 40MB）", final_url=current)
            return current, ctype, bytes(buf)
    raise FetchError("轉址次數過多")


async def _fetch_url_inner(url: str, *, max_pdf_pages: int) -> FetchedDoc:
    """Generic pipeline — no per-site rules:

    1. static GET → PDF / plain text / HTML extraction
    2. a page that declares its own full-text document (citation_pdf_url, rel=alternate PDF)
       or is a thin landing page linking a matching PDF → read that document instead
    3. a page that is still thin (JS-rendered app) → render it in a headless browser whose
       every connection goes through the SSRF-guard proxy, then repeat step 2 on the DOM
    Blocked responses (401/403/429, anti-bot interstitials) are never retried or worked around.
    """
    async with _new_client() as client:
        final, ctype, raw = await _get_bytes(client, url)
        try:
            doc = await asyncio.to_thread(_decode_document, url, final, ctype, raw, max_pdf_pages=max_pdf_pages)
        except FetchError as exc:
            exc.final_url = exc.final_url or final
            raise
        if doc.kind != "web" or "html" not in doc.content_type:
            return doc
        better = await _follow_document_links(client, doc, max_pdf_pages=max_pdf_pages)
        if better:
            return better
        if len(doc.text) >= THIN_PAGE_CHARS:
            return doc
    try:
        rendered = await render_page(final)
    except FetchError:
        if len(doc.text) >= 300:
            return doc
        raise
    if not rendered:
        return doc
    async with _new_client() as client:
        better = await _follow_document_links(client, rendered, max_pdf_pages=max_pdf_pages)
    if better:
        return better
    return rendered if len(rendered.text) > len(doc.text) else doc


# ---------------------------------------------------------------- generic document discovery
THIN_PAGE_CHARS = 1500


class _DocLinkParser(HTMLParser):
    """Collects machine-readable full-text pointers and PDF links from any HTML page."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.declared: list[str] = []
        self.pdf_links: list[tuple[str, str]] = []
        self._a_href: str | None = None
        self._a_hint: bool = False
        self._a_label: str = ""
        self._a_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "meta" and a.get("name", "").lower() in ("citation_pdf_url", "eprints.document_url"):
            if a.get("content"):
                self.declared.append(a["content"])
        elif tag == "link" and "alternate" in a.get("rel", "").lower() and "pdf" in a.get("type", "").lower():
            if a.get("href"):
                self.declared.append(a["href"])
        elif tag == "a" and a.get("href"):
            href = a["href"]
            label = " ".join(x for x in (a.get("aria-label"), a.get("title")) if x).strip()
            has_hint = (
                "pdf" in a.get("type", "").lower()
                or "download" in a
                or bool(re.search(r"\.pdf($|[?#])", href, re.IGNORECASE))
                or bool(re.search(r"\b(pdf|download)\b", label, re.IGNORECASE))
            )
            self._a_href = href
            self._a_hint = has_hint
            self._a_label = label
            self._a_text = []

    def handle_data(self, data: str) -> None:
        if self._a_href is not None:
            self._a_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._a_href is not None:
            txt = re.sub(r"\s+", " ", "".join(self._a_text)).strip()
            combined = f"{self._a_label} {txt}".strip()[:200]
            if self._a_hint or (len(txt) <= 60 and re.search(r"\b(pdf|download)\b", txt, re.IGNORECASE)):
                self.pdf_links.append((self._a_href, combined))
            self._a_href = None
            self._a_hint = False
            self._a_label = ""


def find_document_links(html: str, base_url: str) -> tuple[list[str], list[tuple[str, str]]]:
    parser = _DocLinkParser()
    try:
        parser.feed(html)
        parser.close()
    except Exception:
        pass

    def absolute(h: str) -> str:
        u = urljoin(base_url, h.strip())
        return u if urlparse(u).scheme in ("http", "https") else ""

    declared = [u for u in dict.fromkeys(absolute(h) for h in parser.declared) if u]
    seen: set[str] = set()
    pdfs: list[tuple[str, str]] = []
    for h, t in parser.pdf_links:
        u = absolute(h)
        if u and u not in seen:
            seen.add(u)
            pdfs.append((u, t))
    return declared, pdfs[:60]


def _tokens(s: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]{3,}", s.lower()) if t not in _STOPWORDS}


def pick_matching_pdf(title: str, pdfs: list[tuple[str, str]]) -> str | None:
    """On a thin landing page, pick the document/PDF link whose text/filename best matches the page title."""
    want = _tokens(title)
    if not pdfs:
        return None
    if len(pdfs) == 1:
        url, text = pdfs[0]
        if re.search(r"\.pdf($|[?#])", url, re.IGNORECASE) or len(want & _tokens(text)) >= 1:
            return url
        return None
    best, best_score = None, 0
    for url, text in pdfs:
        score = len(want & _tokens(text + " " + urlparse(url).path.replace("_", " ").replace("-", " ")))
        if score > best_score:
            best, best_score = url, score
    return best if best_score >= 2 else None


async def _follow_document_links(
    client: httpx.AsyncClient, doc: FetchedDoc, *, max_pdf_pages: int
) -> FetchedDoc | None:
    html = doc.meta.pop("_html", None) or ""
    extra_links = doc.meta.pop("_doc_links", None)
    declared, pdfs = find_document_links(html, doc.final_url) if html else ([], [])
    if extra_links:
        e_decl, e_pdfs = extra_links
        declared = list(dict.fromkeys(declared + list(e_decl)))
        seen_p = {u for u, _ in pdfs}
        for u, t in e_pdfs:
            if u not in seen_p:
                seen_p.add(u)
                pdfs.append((u, t))
    targets: list[tuple[str, bool]] = [(u, True) for u in declared[:2]]
    if not targets and len(doc.text) < THIN_PAGE_CHARS:
        m = pick_matching_pdf(doc.title, pdfs)
        if m:
            targets = [(m, False)]
    for target, is_declared in targets:
        try:
            final, ctype, raw = await _get_bytes(client, target)
            sub = await asyncio.to_thread(_decode_document, target, final, ctype, raw, max_pdf_pages=max_pdf_pages)
        except FetchError:
            continue
        sub.meta.pop("_html", None)
        # Candidate anchor downloads are only accepted when the target is actually a PDF
        if not is_declared and sub.kind != "pdf":
            continue
        if len(sub.text) >= max(1000, len(doc.text)):
            if doc.title and (not sub.title or len(sub.title) < 8):
                sub.title = doc.title
            sub.meta = {**sub.meta, "document_url": sub.final_url, "via": "page-declared-document"}
            sub.final_url = doc.final_url
            return sub
    return None


# Anti-bot / proof-of-work interstitials (Anubis, Cloudflare, Akamai…). We never try to solve or
# bypass them: the page is simply rejected so the research agent picks other sources instead.
_CHALLENGE_TITLE_MARKERS = (
    "making sure you're not a bot",
    "just a moment...",
    "attention required! | cloudflare",
    "verify you are human",
    "checking your browser",
    "access denied",
    "pardon our interruption",
    "ddos-guard",
    "human verification",
    "are you a robot",
)
_CHALLENGE_BODY_MARKERS = (
    "making sure you're not a bot",
    "anubis could not load",
    "verify you are human",
    "please verify you are a human",
    "enable javascript and cookies to continue",
    "please complete the security check",
    "checking if the site connection is secure",
)


def looks_like_bot_challenge(title: str, text: str) -> bool:
    if len(text) > 3500:
        return False
    tlow = (title or "").strip().lower()
    if any(m in tlow for m in _CHALLENGE_TITLE_MARKERS):
        return True
    if len(text) > 2500:
        return False
    blow = text[:1500].lower()
    if any(m in blow for m in _CHALLENGE_BODY_MARKERS):
        return True
    return "cloudflare" in blow and "ray id" in blow


def _decode_document(url: str, final_url: str, ctype: str, raw: bytes, *, max_pdf_pages: int) -> FetchedDoc:
    is_pdf = "application/pdf" in ctype or raw[:5] == b"%PDF-"
    if is_pdf:
        title, text, meta = extract_pdf_text(raw, max_pages=max_pdf_pages)
        return FetchedDoc(url, final_url, ctype or "application/pdf", title, text, "pdf", meta)
    charset = "utf-8"
    m = re.search(r"charset=([\w\-]+)", ctype)
    if m:
        charset = m.group(1)
    try:
        body = raw.decode(charset, errors="replace")
    except LookupError:
        body = raw.decode("utf-8", errors="replace")
    if "html" in ctype or re.search(r"<html|<body|<!doctype html", body[:2000], re.IGNORECASE):
        return _html_doc(url, final_url, body, ctype or "text/html")
    if ctype.startswith("text/") or not ctype:
        name = urlparse(final_url).path.rsplit("/", 1)[-1]
        return FetchedDoc(url, final_url, ctype or "text/plain", name[:200], normalize_text(body), "web")
    raise FetchError(f"不支援的內容類型：{ctype}")


def _html_doc(url: str, final_url: str, html: str, ctype: str = "text/html") -> FetchedDoc:
    title, text = extract_html_text(html)
    if looks_like_bot_challenge(title, text):
        raise FetchError("網站啟用反機器人驗證（不會嘗試繞過），略過此來源", final_url=final_url, blocked=True)
    return FetchedDoc(url, final_url, ctype, title, text, "web", {"_html": html[:3_000_000]})


# ---------------------------------------------------------------- headless rendering (JS pages)
# A real browser renders pages whose static HTML is an empty JS shell. Chromium is forced
# through a local CONNECT-only proxy that DNS-resolves and checks every destination with the
# same public-IP rule as the static fetcher (incl. redirects, XHR, sub-resources), so a page can
# never make the browser reach localhost / LAN / tailnet. Plain-http requests are refused.
RENDER_TIMEOUT_SEC = 25.0
RENDER_SETTLE_MS = 5000
_render_sem: asyncio.Semaphore | None = None


def _render_semaphore() -> asyncio.Semaphore:
    global _render_sem
    if _render_sem is None:
        _render_sem = asyncio.Semaphore(2)
    return _render_sem


async def _resolve_public(host: str, port: int) -> list[str]:
    low = host.lower().rstrip(".").strip("[]")
    if port not in (443, 8443):
        raise FetchError(f"不允許的連接埠：{port}")
    if low in ("localhost",) or low.endswith((".local", ".internal", ".ts.net")):
        raise FetchError("禁止存取內部主機")
    infos = await asyncio.get_running_loop().getaddrinfo(low, port, type=socket.SOCK_STREAM)
    addrs = list(dict.fromkeys(info[4][0] for info in infos))
    if not addrs or not all(_ip_is_public(a) for a in addrs):
        raise FetchError("目標解析到非公開位址，已拒絕")
    # Prefer IPv4 first, then IPv6, while strictly connecting only to verified public IPs
    addrs.sort(key=lambda a: (":" in a))
    return addrs


class GuardProxy:
    """Minimal CONNECT proxy that only tunnels to public IPs (resolved once, no rebinding)."""

    def __init__(self) -> None:
        self.server: asyncio.base_events.Server | None = None
        self.port = 0
        self._tasks: set[asyncio.Task[Any]] = set()
        self._writers: set[asyncio.StreamWriter] = set()

    async def __aenter__(self) -> "GuardProxy":
        self.server = await asyncio.start_server(self._on_client, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exc: Any) -> None:
        if self.server:
            self.server.close()
        for w in list(self._writers):
            try:
                w.close()
            except Exception:
                pass
        for t in list(self._tasks):
            t.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        self._writers.clear()

    def _on_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.create_task(self._handle(reader, writer))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _open_public(self, ips: list[str], port: int) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        last_exc: Exception | None = None
        for ip in ips[:4]:
            try:
                return await asyncio.wait_for(asyncio.open_connection(ip, port), timeout=8)
            except Exception as exc:
                last_exc = exc
        raise last_exc or OSError("無法連線至目標位址")

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._writers.add(writer)
        up_w: asyncio.StreamWriter | None = None
        try:
            try:
                head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=10)
                line = head.split(b"\r\n", 1)[0].decode("latin-1")
                method, target, _ver = line.split(" ", 2)
                if method.upper() != "CONNECT":
                    writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
                    await writer.drain()
                    return
                host, _, port_s = target.rpartition(":")
                port = int(port_s)
                ips = await _resolve_public(host, port)
                up_r, up_w = await self._open_public(ips, port)
                self._writers.add(up_w)
            except Exception:
                try:
                    writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
                    await writer.drain()
                except Exception:
                    pass
                return
            writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await writer.drain()

            async def pipe(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
                try:
                    while data := await r.read(65536):
                        w.write(data)
                        await w.drain()
                except Exception:
                    pass
                finally:
                    try:
                        if w.can_write_eof():
                            w.write_eof()
                    except Exception:
                        pass

            await asyncio.gather(pipe(reader, up_w), pipe(up_r, writer))
        finally:
            for w in (writer, up_w):
                if w is not None:
                    self._writers.discard(w)
                    try:
                        w.close()
                    except Exception:
                        pass


# Generic DOM walker for headless rendering: reads both light DOM and open W3C Shadow DOM,
# skips navigation/modal chrome, preserves heading levels, and collects standard document links.
_DOM_EXTRACT_JS = """() => {
  const SKIP = new Set([
    'SCRIPT','STYLE','NOSCRIPT','SVG','NAV','FOOTER','HEADER','ASIDE',
    'FORM','IFRAME','BUTTON','SELECT','OPTION','TEMPLATE','CANVAS','DIALOG'
  ]);
  const SKIP_ROLES = new Set(['navigation','banner','contentinfo','dialog','alertdialog','menu','menubar']);
  const BLOCK = new Set([
    'P','DIV','SECTION','ARTICLE','MAIN','LI','UL','OL','DL','DT','DD',
    'BR','TR','TABLE','BLOCKQUOTE','PRE','FIGURE','FIGCAPTION','HR','CAPTION'
  ]);
  const HEADINGS = {H1:1, H2:2, H3:3, H4:4, H5:5, H6:6};
  const allParts = [], mainParts = [];
  const declared = [], pdfLinks = [];
  let hasShadow = false;

  function emit(s, inMain) {
    allParts.push(s);
    if (inMain) mainParts.push(s);
  }
  function isHidden(el) {
    if (el.hidden || el.getAttribute('aria-hidden') === 'true') return true;
    const role = (el.getAttribute('role') || '').toLowerCase();
    return SKIP_ROLES.has(role);
  }
  function scanLinks(root) {
    if (!root || !root.querySelectorAll) return;
    for (const m of root.querySelectorAll('meta[name], link[rel]')) {
      if (m.tagName === 'META') {
        const n = (m.getAttribute('name') || '').toLowerCase();
        const c = m.getAttribute('content') || '';
        if ((n === 'citation_pdf_url' || n === 'eprints.document_url') && c) declared.push(c);
      } else {
        const r = (m.getAttribute('rel') || '').toLowerCase();
        const t = (m.getAttribute('type') || '').toLowerCase();
        const h = m.getAttribute('href') || '';
        if (r.includes('alternate') && t.includes('pdf') && h) declared.push(h);
      }
    }
    for (const a of root.querySelectorAll('a[href]')) {
      const href = a.href || '';
      if (!href.startsWith('http://') && !href.startsWith('https://')) continue;
      const type = (a.getAttribute('type') || '').toLowerCase();
      const label = [a.getAttribute('aria-label'), a.getAttribute('title'), (a.textContent || '').trim()]
        .filter(Boolean).join(' ').replace(/\\s+/g, ' ').trim().slice(0, 200);
      if (type.includes('pdf') || a.hasAttribute('download')
          || /\\.pdf($|[?#])/i.test(href)
          || /\\b(pdf|download)\\b/i.test(label)) {
        pdfLinks.push([href, label]);
      }
    }
    for (const el of root.querySelectorAll('*')) {
      if (el.shadowRoot) { hasShadow = true; scanLinks(el.shadowRoot); }
    }
  }
  function walk(node, inMain, inPre) {
    if (!node) return;
    if (node.nodeType === 3) {
      const s = inPre ? node.textContent : node.textContent.replace(/\\s+/g, ' ');
      if (s) emit(s, inMain);
      return;
    }
    if (node.nodeType === 1) {
      const tag = node.tagName;
      if (SKIP.has(tag) || isHidden(node)) return;
      const role = (node.getAttribute('role') || '').toLowerCase();
      const nextMain = inMain || tag === 'MAIN' || tag === 'ARTICLE' || role === 'main';
      const h = HEADINGS[tag];
      if (h) emit('\\n\\n' + '#'.repeat(Math.min(h, 4)) + ' ', nextMain);
      else if (tag === 'PRE') emit('\\n', nextMain);
      else if (tag === 'TD' || tag === 'TH') emit(' | ', nextMain);
      else if (BLOCK.has(tag)) emit(tag === 'LI' ? '\\n- ' : '\\n', nextMain);
      const nextPre = inPre || tag === 'PRE';
      if (node.shadowRoot) { hasShadow = true; walk(node.shadowRoot, nextMain, nextPre); }
      for (const ch of node.childNodes) walk(ch, nextMain, nextPre);
      if (h || tag === 'PRE' || BLOCK.has(tag)) emit('\\n', nextMain);
      return;
    }
    if (node.nodeType === 11) {
      for (const ch of node.childNodes) walk(ch, inMain, inPre);
    }
  }
  scanLinks(document);
  if (document.body) walk(document.body, false, false);
  return {
    title: document.title || '',
    mainText: mainParts.join(''),
    allText: allParts.join(''),
    declared: declared.slice(0, 10),
    pdfLinks: pdfLinks.slice(0, 60),
    hasShadow,
  };
}"""


async def render_page(url: str) -> FetchedDoc | None:
    """Render a public https page with headless Chromium; None if rendering is unavailable."""
    if urlparse(url).scheme != "https":
        return None
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        return None
    await assert_public_url(url)
    async with _render_semaphore():
        try:
            return await asyncio.wait_for(_render(url, async_playwright), timeout=RENDER_TIMEOUT_SEC + 10)
        except FetchError:
            raise
        except Exception:
            return None


async def _render(url: str, async_playwright: Any) -> FetchedDoc | None:
    async with GuardProxy() as proxy, async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            proxy={"server": f"http://127.0.0.1:{proxy.port}", "bypass": "<-loopback>"},
            args=["--force-webrtc-ip-handling-policy=disable_non_proxied_udp", "--disable-quic"],
        )
        try:
            ctx = await browser.new_context(
                accept_downloads=False, locale="en-US", service_workers="block", user_agent=USER_AGENT
            )

            async def lean(route: Any) -> None:
                if route.request.resource_type in ("image", "media", "font"):
                    await route.abort()
                else:
                    await route.continue_()

            await ctx.route("**/*", lean)
            page = await ctx.new_page()
            resp = await page.goto(url, wait_until="domcontentloaded", timeout=RENDER_TIMEOUT_SEC * 1000)
            if resp is not None and resp.status in BLOCKED_STATUS:
                raise FetchError(f"HTTP {resp.status}：網站拒絕自動化讀取（不會嘗試繞過）", final_url=url, blocked=True)
            try:
                await page.wait_for_load_state("networkidle", timeout=RENDER_SETTLE_MS)
            except Exception:
                pass
            dom = await page.evaluate(_DOM_EXTRACT_JS)
            html = await page.content()
            final = page.url if urlparse(page.url).scheme == "https" else url
        finally:
            await browser.close()
    title = normalize_text(dom.get("title") or "").replace("\n", " ")[:200]
    dom_main = normalize_text(dom.get("mainText") or "")
    dom_all = normalize_text(dom.get("allText") or "")
    dom_text = dom_main if len(dom_main) >= 600 else dom_all
    light_title, light_text = extract_html_text(html)
    text = dom_text if (dom.get("hasShadow") or len(dom_text) >= len(light_text)) else light_text
    title = title or light_title
    if looks_like_bot_challenge(title, text):
        raise FetchError("網站啟用反機器人驗證（不會嘗試繞過），略過此來源", final_url=final, blocked=True)
    declared = [urljoin(final, u) for u in (dom.get("declared") or []) if u]
    pdfs = [(urljoin(final, u), str(t or "")) for u, t in (dom.get("pdfLinks") or []) if u]
    return FetchedDoc(
        url,
        final,
        "text/html",
        title,
        text,
        "web",
        {"_html": html[:3_000_000], "_doc_links": (declared, pdfs), "rendered": True},
    )


# ---------------------------------------------------------------- extraction
_SKIP_TAGS = {
    "script", "style", "noscript", "svg", "nav", "footer", "header", "aside", "form",
    "iframe", "button", "select", "option", "template", "canvas", "head", "dialog",
}
_BLOCK_TAGS = {
    "p", "div", "section", "article", "main", "li", "ul", "ol", "dl", "dt", "dd", "br",
    "tr", "table", "blockquote", "pre", "figure", "figcaption", "hr", "caption",
}
_HEADING_TAGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip_depth = 0
        self.main_depth = 0
        self.in_title = False
        self.in_pre = 0
        self.title_parts: list[str] = []
        self.all_parts: list[str] = []
        self.main_parts: list[str] = []
        self.heading_level = 0

    def _emit(self, s: str) -> None:
        self.all_parts.append(s)
        if self.main_depth > 0:
            self.main_parts.append(s)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "title":
            self.in_title = True
            return
        if tag in _SKIP_TAGS:
            self.skip_depth += 1
            return
        if self.skip_depth:
            return
        role = dict(attrs).get("role") or ""
        if tag in ("main", "article") or role == "main":
            self.main_depth += 1
        if tag in _HEADING_TAGS:
            self.heading_level = _HEADING_TAGS[tag]
            self._emit("\n\n" + "#" * min(self.heading_level, 4) + " ")
        elif tag == "pre":
            self.in_pre += 1
            self._emit("\n")
        elif tag in ("td", "th"):
            self._emit(" | ")
        elif tag in _BLOCK_TAGS:
            self._emit("\n")
            if tag == "li":
                self._emit("- ")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self.in_title = False
            return
        if tag in _SKIP_TAGS:
            if self.skip_depth:
                self.skip_depth -= 1
            return
        if self.skip_depth:
            return
        if tag in _HEADING_TAGS:
            self.heading_level = 0
            self._emit("\n")
        elif tag == "pre":
            self.in_pre = max(0, self.in_pre - 1)
            self._emit("\n")
        elif tag in _BLOCK_TAGS:
            self._emit("\n")
        if tag in ("main", "article") and self.main_depth:
            self.main_depth -= 1

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title_parts.append(data)
            return
        if self.skip_depth:
            return
        if self.in_pre:
            self._emit(data)
        else:
            self._emit(re.sub(r"\s+", " ", data))


def normalize_text(text: str, *, max_chars: int = MAX_TEXT_CHARS) -> str:
    lines: list[str] = []
    prev = ""
    for raw_line in text.replace("\r", "\n").split("\n"):
        line = re.sub(r"[ \t\u00a0]+", " ", raw_line).strip()
        if line in ("", "-", "|", "- |"):
            if lines and lines[-1] != "":
                lines.append("")
            continue
        if line == prev:
            continue
        lines.append(line)
        prev = line
    out = "\n".join(lines).strip()
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out[:max_chars]


def extract_html_text(html: str) -> tuple[str, str]:
    parser = _TextExtractor()
    try:
        parser.feed(html)
        parser.close()
    except Exception:
        pass
    title = normalize_text("".join(parser.title_parts)).replace("\n", " ")[:200]
    main_text = normalize_text("".join(parser.main_parts))
    all_text = normalize_text("".join(parser.all_parts))
    text = main_text if len(main_text) >= 1200 else all_text
    return title, text


def extract_pdf_text(raw: bytes, *, max_pages: int = MAX_PDF_PAGES_AUTO) -> tuple[str, str, dict[str, Any]]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover
        raise FetchError("伺服器未安裝 PDF 解析套件") from exc
    try:
        reader = PdfReader(io.BytesIO(raw))
    except Exception as exc:
        raise FetchError(f"PDF 解析失敗：{exc}") from exc
    total = len(reader.pages)
    title = ""
    try:
        if reader.metadata and reader.metadata.title:
            title = str(reader.metadata.title)[:200]
    except Exception:
        title = ""
    parts: list[str] = []
    used = 0
    # poppler's pdftotext keeps word spacing on Arm/TeX PDFs where pypdf glues words together
    pages_text = _pdftotext_pages(raw, max_pages)
    if pages_text is not None:
        for i, t in enumerate(pages_text):
            t = normalize_text(t)
            if t:
                parts.append(f"\n\n# p.{i + 1}\n{t}")
                used += len(t)
            if used > MAX_PDF_TEXT_CHARS:
                break
        return (
            title,
            normalize_text("".join(parts), max_chars=MAX_PDF_TEXT_CHARS),
            {"pages_total": total, "pages_read": min(total, max_pages), "extractor": "pdftotext"},
        )
    for i, page in enumerate(reader.pages[:max_pages]):
        try:
            t = page.extract_text() or ""
        except Exception:
            t = ""
        t = normalize_text(t)
        if t:
            parts.append(f"\n\n# p.{i + 1}\n{t}")
            used += len(t)
        if used > MAX_PDF_TEXT_CHARS:
            break
    pages_read = min(total, max_pages)
    return (
        title,
        normalize_text("".join(parts), max_chars=MAX_PDF_TEXT_CHARS),
        {"pages_total": total, "pages_read": pages_read},
    )


def _pdftotext_pages(raw: bytes, max_pages: int) -> list[str] | None:
    exe = shutil.which("pdftotext")
    if not exe:
        return None
    try:
        with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
            f.write(raw)
            f.flush()
            out = subprocess.run(
                [exe, "-q", "-enc", "UTF-8", "-l", str(max(1, max_pages)), f.name, "-"],
                capture_output=True,
                timeout=180,
                check=False,
            )
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    pages = out.stdout.decode("utf-8", errors="replace").split("\f")
    if sum(len(p.strip()) for p in pages) < 200:
        return None
    return pages


# ---------------------------------------------------------------- chunking
def chunk_text(text: str, *, target: int = CHUNK_TARGET_CHARS, max_chunks: int | None = MAX_CHUNKS) -> list[dict[str, str]]:
    """Split normalized text into heading-aware chunks of roughly `target` chars."""
    chunks: list[dict[str, str]] = []
    heading = ""
    buf: list[str] = []
    size = 0

    def flush() -> None:
        nonlocal buf, size
        body = "\n".join(buf).strip()
        if len(body) >= 40:
            chunks.append({"heading": heading[:160], "text": body})
        buf = []
        size = 0

    for para in re.split(r"\n\s*\n", text):
        para = para.strip()
        if not para:
            continue
        hm = re.match(r"^(#{1,6})\s+(.+)$", para.split("\n", 1)[0])
        if hm:
            if size >= target * 0.35:
                flush()
            heading = hm.group(2).strip()
            rest = para.split("\n", 1)[1].strip() if "\n" in para else ""
            if not rest:
                continue
            para = rest
        while len(para) > target * 1.6:
            cut = para.rfind("。", 0, target)
            if cut < target * 0.4:
                cut = para.rfind(". ", 0, target)
            if cut < target * 0.4:
                cut = target
            piece, para = para[: cut + 1], para[cut + 1 :].strip()
            if size + len(piece) > target and buf:
                flush()
            buf.append(piece)
            size += len(piece)
            flush()
        if size + len(para) > target and buf:
            flush()
        buf.append(para)
        size += len(para)
        if max_chunks is not None and len(chunks) >= max_chunks:
            break
    if buf and (max_chunks is None or len(chunks) < max_chunks):
        flush()
    return chunks if max_chunks is None else chunks[:max_chunks]


def keep_relevant_chunks(
    chunks: list[dict[str, str]], terms: dict[str, float], *, limit: int = MAX_CHUNKS, head: int = 3
) -> list[dict[str, str]]:
    """For long documents keep the first `head` chunks + the most keyword-relevant ones (original order)."""
    if len(chunks) <= limit:
        return chunks
    scored = sorted(
        range(len(chunks)),
        key=lambda i: -score_chunk(chunks[i].get("heading", "") + "\n" + chunks[i].get("text", ""), terms),
    )
    keep = set(range(min(head, len(chunks))))
    for i in scored:
        if len(keep) >= limit:
            break
        keep.add(i)
    return [chunks[i] for i in sorted(keep)]


# ---------------------------------------------------------------- keyword relevance
_ASCII_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9_\-/\.]{1,40}")
_CJK_RUN = re.compile(r"[\u4e00-\u9fff]{2,}")
_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "are", "was", "not",
    "what", "how", "why", "vs", "via", "its", "can", "has", "use",
}


def build_query_terms(*texts: str) -> dict[str, float]:
    terms: dict[str, float] = {}
    for idx, t in enumerate(texts):
        weight = 3.0 if idx == 0 else 1.0
        for tok in _ASCII_TOKEN.findall(t or ""):
            low = tok.lower().strip(".-/")
            if len(low) < 2 or low in _STOPWORDS:
                continue
            terms[low] = max(terms.get(low, 0.0), weight * (1.6 if tok.isupper() and len(tok) >= 3 else 1.0))
        for run in _CJK_RUN.findall(t or ""):
            for i in range(len(run) - 1):
                bg = run[i : i + 2]
                terms[bg] = max(terms.get(bg, 0.0), weight * 0.5)
    return terms


def score_chunk(text: str, terms: dict[str, float]) -> float:
    if not terms:
        return 0.0
    low = text.lower()
    score = 0.0
    for term, w in terms.items():
        cnt = low.count(term)
        if cnt:
            score += w * (1.0 + min(cnt, 6) * 0.35)
    return score / (1.0 + len(text) / 4000.0)
