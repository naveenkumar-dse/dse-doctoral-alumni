"""Read public affiliation evidence. Every redirect gets fresh policy and DNS checks."""
import http.client
import ipaddress
import re
import os
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import time
from urllib.parse import parse_qsl, quote, unquote, urljoin, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

_LIMIT = 3 * 1024 * 1024
_TIMEOUT = 12.0
_DELAY = 0.75
_AGENT = "DSEAffiliationChecker"
_SKIP = ("linkedin.com", "lnkd.in", "facebook.com", "fb.com", "instagram.com",
         "twitter.com", "x.com", "t.co", "youtube.com", "youtu.be", "tiktok.com",
         "threads.net", "reddit.com", "archive.org", "archive.is", "archive.ph",
         "localhost", "local", "internal", "onion", "arpa", "test", "invalid")
_FILES = re.compile(r"\.(exe|msi|dmg|pkg|sh|bat|cmd|jar|js|apk|zip|rar|7z|tar|gz|iso|"
                    r"doc[mx]?|xls[mx]?|ppt[xm]?|csv|mp[34]|avi|png|jpg|svg)(?:[;/]|$)", re.I)
_SECRETS = re.compile(r"token|password|passwd|secret|credential|signature|api.?key|"
                      r"^(?:auth|key|sig|session|access|code|jwt|sso)$", re.I)
_REDIRECT = {301, 302, 303, 307, 308}
_TLS = ssl.create_default_context()


class _Stop(Exception):
    pass


def _canonical(url):
    if not isinstance(url, str) or len(url) > 4096 or re.search(r"[\x00-\x20\x7f\\]", url):
        raise _Stop("blocked")
    p = urlsplit(url)
    if p.scheme not in ("http", "https") or not p.hostname or "@" in p.netloc or ":" in p.netloc:
        raise _Stop("blocked")
    host = p.hostname.encode("idna").decode("ascii").lower().removesuffix(".")
    if (len(host) > 253 or "." not in host or not host.rsplit(".", 1)[1].isalpha()
            or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", s)
                   for s in host.split("."))
            or any(host == d or host.endswith("." + d) for d in _SKIP)):
        raise _Stop("blocked")
    if (_FILES.search(unquote(p.path)) or re.search(r"%(?:00|0a|0d|5c)", url, re.I)
            or any(_SECRETS.search(k) or _FILES.search(v) for k, v in parse_qsl(p.query))):
        raise _Stop("blocked")
    return urlunsplit(("https", host, quote(p.path or "/", safe="/:@!$&'()*+,;=-._~%"),
                       quote(p.query, safe="/?:@!$&'()*+,;=-._~%"), ""))


def safe_url(url: str) -> bool:
    """Syntactic check only. Network addresses are checked just before connecting."""
    try:
        _canonical(url)
        return True
    except (_Stop, ValueError, UnicodeError):
        return False


def _remaining(end):
    left = end - time.monotonic()
    if left <= 0:
        raise _Stop("timeout")
    return left


def _public(address):
    ip = ipaddress.ip_address(address)
    if not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_link_local:
        return False
    if ip.version == 6:
        return not (ip.ipv4_mapped or ip.sixtofour or ip.teredo or ip.is_site_local
                    or ip in ipaddress.ip_network("3fff::/20"))
    return ip not in ipaddress.ip_network("192.0.0.0/24")


def _connect(host, end, port=443):
    if port != 443 and (host != 'econdse.org' or port != 80):
        raise _Stop('blocked')
    addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not addresses or not all(_public(a[4][0]) for a in addresses):
        raise _Stop("blocked")
    for family, kind, proto, _, target in addresses[:4]:
        # Connect to the checked sockaddr, keeping the original name for TLS and HTTP.
        with socket.socket(family, kind, proto) as raw:
            raw.settimeout(min(3, _remaining(end)))
            try:
                raw.connect(target)
            except OSError:
                continue
            raw.settimeout(_remaining(end))
            if port==80:
                return raw.dup()
            return _TLS.wrap_socket(raw, server_hostname=host)
    raise _Stop("network")


def _request(url, end, limit):
    p = urlsplit(url)
    legacy = p.scheme=='http'
    if legacy and not department_url(url) and url!='http://econdse.org/robots.txt':
        raise _Stop('blocked')
    conn = http.client.HTTPConnection(p.hostname) if legacy else http.client.HTTPSConnection(p.hostname, context=_TLS)
    conn.auto_open = False
    try:
        conn.sock = _connect(p.hostname, end, 80) if legacy else _connect(p.hostname, end)
        conn.request("GET", p.path + ("?" + p.query if p.query else ""),
                     headers={"User-Agent": _AGENT + "/1.0", "Accept-Encoding": "identity"})
        with conn.getresponse() as response:
            headers = response.headers
            if response.status != 200:
                return response.status, headers, b""
            if headers.get("Content-Encoding", "identity").lower() != "identity":
                raise _Stop("unsupported")
            if int(headers.get("Content-Length", 0)) > limit:
                raise _Stop("oversize")
            data = response.read(limit + 1)
            if len(data) > limit:
                raise _Stop("oversize")
            return 200, headers, data
    finally:
        conn.close()


def _redirect(url, headers):
    location = headers.get("Location")
    if not location or re.search(r"[\x00-\x20\x7f\\]", location):
        raise _Stop("redirect")
    target = urljoin(url, location)
    if urlsplit(target).scheme != "https":
        raise _Stop("redirect")
    return _canonical(target)


class _Host:
    def __init__(self):
        self.lock = threading.Lock()
        self.next_at = 0.0
        self.rules = None
        self.delay = _DELAY

    def get(self, url, end, limit):
        wait = max(0.0, self.next_at - time.monotonic())
        if wait >= _remaining(end):
            raise _Stop("timeout")
        if wait:
            time.sleep(wait)
        self.next_at = time.monotonic() + self.delay
        return _request(url, end, limit)

    def robots(self, url, end):
        path = urljoin(url, "/robots.txt")
        for _ in range(3):
            status, headers, data = self.get(path, end, 512 * 1024)
            if status not in _REDIRECT:
                break
            path = _redirect(path, headers)
            if urlsplit(path).hostname != urlsplit(url).hostname:
                raise _Stop("robots")
        rules = RobotFileParser()
        if status in (404, 410):
            rules.allow_all = True
        elif status == 200 and not data.lstrip().startswith(b"<"):
            rules.parse(data.decode("utf-8-sig", "replace").splitlines())
            rate = rules.request_rate(_AGENT)
            self.delay = max(self.delay, rules.crawl_delay(_AGENT) or 0,
                             rate.seconds / rate.requests if rate and rate.requests else 0)
            self.next_at = time.monotonic() + self.delay
        else:
            rules.disallow_all = True
        self.rules = rules
        return len(data)

    def read(self, url, end, limit):
        if not self.lock.acquire(timeout=_remaining(end)):
            raise _Stop("timeout")
        try:
            cost = 0 if self.rules else self.robots(url, end)
            if not self.rules.can_fetch(_AGENT, url):
                raise _Stop("robots")
            status, headers, body = self.get(url, end, limit - cost)
            return status, headers, body, cost
        finally:
            self.lock.release()


_hosts = {}
_guard = threading.Lock()


def _pdf(body, end, pages=20):
    tool = shutil.which("pdftotext")
    if not tool:
        raise _Stop("pdf_unavailable")
    with tempfile.TemporaryFile() as output:
        result = subprocess.run([tool, "-q", "-f", "1", "-l", str(pages), "-enc", "UTF-8", "-", "-"],
                                input=body, stdout=output, stderr=subprocess.DEVNULL,
                                env={"LANG": "C"}, timeout=min(3, _remaining(end)))
        output.seek(0)
        text = output.read(_LIMIT).decode("utf-8", "replace").strip()
        if result.returncode or not text:
            raise _Stop("pdf_unreadable")
        return text


def _read(url, end, sitemap=False):
    seen = set()
    permanent = True
    budget = _LIMIT
    for _ in range(6):
        if url in seen:
            raise _Stop("redirect")
        seen.add(url)
        with _guard:
            host = _hosts.setdefault(urlsplit(url).hostname, _Host())
        status, headers, body, cost = host.read(url, end, budget)
        budget -= cost
        if status in _REDIRECT:
            permanent &= status in (301, 308)
            target = _redirect(url, headers)
            if sitemap and urlsplit(url).hostname.removeprefix('www.')!=urlsplit(target).hostname.removeprefix('www.'):
                raise _Stop('domain_change')
            url = target
            continue
        if status != 200:
            raise _Stop("http_" + str(status))
        mime = headers.get_content_type()
        if sitemap:
            if (mime not in ("text/xml","application/xml","text/plain","application/xhtml+xml")
                    or b"\x00" in body or b"<!DOCTYPE" in body.upper() or b"<!ENTITY" in body.upper()):
                raise _Stop("unsupported")
            return dict(url=url,status="ok",xml=body.decode("utf-8-sig","replace"))
        html = pdf_text = ""
        if mime == "application/pdf" and body.startswith(b"%PDF-"):
            if os.getenv("DSE_REPLAY") == "1":
                raise _Stop("pdf_disabled")
            pages = 120 if urlsplit(url).hostname=='duls.du.ac.in' else 20
            # Only the two public RTL catalogues need a longer page range.
            if url in ('https://crl.du.ac.in/rtl/THESIS1.pdf','https://crl.du.ac.in/rtl/classtheses.pdf'):
                pages = 300
            pdf_text = _pdf(body, end, pages)
        elif (mime in ("text/html", "application/xhtml+xml")
              and headers.get_content_disposition() != "attachment" and b"\x00" not in body):
            html = body.decode(headers.get_content_charset() or "utf-8", "replace")
        else:
            raise _Stop("unsupported")
        return dict(url=url, status="ok", html=html, pdf_text=pdf_text,
                    permanent=permanent and len(seen) > 1)
    raise _Stop("redirect")


_DEPARTMENT = re.compile(
    r"http://econdse\.org/(?:dept-notices/|faculty/|wp-json/wp/v2/media\?search=viva&per_page=20|"
    r"wp-content/uploads/(?:[0-9]{4}/[0-9]{2}/)?[a-zA-Z0-9][a-zA-Z0-9_.()-]{0,150}\.[pP][dD][fF])?"
)

def department_url(url):
    return isinstance(url,str) and '..' not in url.split('/') and bool(_DEPARTMENT.fullmatch(url))

def department_fetch(url):
    """Isolated legacy notice reader. Never pass these pages to the affiliation checker."""
    return _bounded_read(url,legacy=True)

def _department(url,end):
    if not department_url(url):
        raise _Stop("blocked")
    with _guard:
        host = _hosts.setdefault("http://econdse.org",_Host())
    status,headers,body,cost=host.read(url,end,_LIMIT)
    if status!=200:
        raise _Stop("http_"+str(status))
    mime=headers.get_content_type()
    if url.lower().endswith(".pdf") and mime=="application/pdf" and body.startswith(b"%PDF-"):
        if os.getenv("DSE_REPLAY")=="1":
            raise _Stop("pdf_disabled")
        return dict(status="ok",pdf_text=_pdf(body,end,3))
    if mime in ("application/json","text/html") and not url.lower().endswith(".pdf"):
        return dict(status="ok",html=body.decode("utf-8","replace"))
    raise _Stop("unsupported")

def fetch(url: str) -> dict:
    return _bounded_read(url)

def fetch_sitemap(url):
    return _bounded_read(url,sitemap=True)

def _bounded_read(url,legacy=False,sitemap=False):
    """Return HTML or PDF evidence. Fail closed without exposing request details."""
    result = dict(url="", status="timeout", html="", pdf_text="", permanent=False)
    end = time.monotonic() + _TIMEOUT

    def run():
        try:
            if legacy:
                result['url']=url
                result.update(_department(url,end))
                return
            result["url"] = _canonical(url)
            if sitemap:
                result.update(_read(result["url"], end, sitemap=True))
            else:
                result.update(_read(result["url"], end))
        except _Stop as stop:
            result["status"] = str(stop)
        except (TimeoutError, socket.timeout, subprocess.TimeoutExpired):
            result["status"] = "timeout"
        except Exception:
            result["status"] = "network"

    # getaddrinfo and slow trickle responses can outlast individual socket timeouts.
    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(max(0, end - time.monotonic()))
    return result.copy()
