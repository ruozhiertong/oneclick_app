"""HTTP transport with several fallbacks.

Why several: macOS' bundled Python resets the TLS handshake against some
CDN hosts (urllib.error.URLError: [Errno 54] Connection reset by peer)
while curl / requests -- different TLS stacks and different IPv4/IPv6
routing -- succeed.  The original relay download used urllib only, so the
standalone app tries the stacks in turn.

Each transport sends the *same* bytes, so a fallback changes nothing about
what the server receives.
"""

import json
import logging
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

log = logging.getLogger("oneclick.transport")

_LOG_DIR = None


def _log_dir():
    """日志目录与 gui.py 的 APP_DIR 对齐：打包版放 app 所在目录，开发版放项目根。"""
    global _LOG_DIR
    if _LOG_DIR is not None:
        return _LOG_DIR
    try:
        from gui import APP_DIR
        _LOG_DIR = Path(APP_DIR) / "log"
    except ImportError:
        _LOG_DIR = Path(__file__).resolve().parents[1] / "log"
    return _LOG_DIR


def _log_error(kind, method, url, **info):
    """追加一条 JSON 错误日志，不阻断请求。"""
    import time
    entry = {"time": time.strftime("%Y-%m-%dT%H:%M:%S"),
             "kind": kind, "method": method, "url": url}
    entry.update(info)
    try:
        d = _log_dir()
        d.mkdir(parents=True, exist_ok=True)
        with open(d / "transport_errors.log", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass
    log.error("%s %s %s -> %s", kind, method, url, info.get("error", ""))

# A browser-ish UA is accepted by every CDN; the relay's own download used
# "curl/8.4.0", which some hosts now reject.
BROWSER_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

# Ask for PNG/JPEG only: a CDN that honours "image/*" may otherwise hand
# back WebP/AVIF, which the local compositing does not expect.
IMAGE_ACCEPT = "image/png,image/jpeg,image/*;q=0.8"

IMAGE_MAGIC = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"RIFF", b"GIF87a",
               b"GIF89a", b"BM", b"II*\x00", b"MM\x00*")


def looks_like_image(raw):
    """True when the payload starts with a known image file signature."""
    return any(raw.startswith(magic) for magic in IMAGE_MAGIC)


class TransportError(RuntimeError):
    """Every transport failed (DNS, TCP, TLS or timeout)."""


class Response:
    __slots__ = ("status", "headers", "body")

    def __init__(self, status=0, headers=None, body=b""):
        self.status = int(status or 0)
        self.headers = dict(headers or {})
        self.body = bytes(body or b"")

    def header(self, name, default=""):
        target = str(name or "").lower()
        for key, value in self.headers.items():
            if str(key).lower() == target:
                return value
        return default

    @property
    def content_type(self):
        return str(self.header("Content-Type") or "").split(";")[0].strip().lower()

    def json(self):
        import json

        return json.loads(self.body.decode("utf-8", "replace"))


class Transport:
    """Send one HTTP request, trying urllib -> requests -> curl.

    * proxy            explicit proxy URL, e.g. "http://127.0.0.1:7890"
    * use_env_proxy    honour HTTP_PROXY / HTTPS_PROXY / NO_PROXY (default)
    * insecure         skip TLS verification (corporate MITM proxies)
    * ca_bundle        custom CA bundle path
    """

    def __init__(self, timeout=60.0, proxy="", use_env_proxy=True,
                 insecure=False, ca_bundle=""):
        self.timeout = float(timeout or 60.0)
        self.proxy = str(proxy or "").strip()
        self.use_env_proxy = bool(use_env_proxy)
        self.insecure = bool(insecure)
        self.ca_bundle = str(ca_bundle or "").strip()
        self._proxy_handler = self._build_proxy_handler()
        self._ssl_context = self._build_ssl_context()

    # -- configuration --------------------------------------------------
    def _build_proxy_handler(self):
        if self.proxy:
            return urllib.request.ProxyHandler({"http": self.proxy,
                                                "https": self.proxy})
        if self.use_env_proxy:
            return urllib.request.ProxyHandler()
        return urllib.request.ProxyHandler({})

    def _build_ssl_context(self):
        try:
            context = ssl.create_default_context(cafile=self.ca_bundle or None)
        except Exception as exc:
            _log_error("ssl_context", "-", "-", ca_bundle=self.ca_bundle,
                       error=str(exc))
            context = ssl.create_default_context()
        if self.insecure:
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
        return context

    def describe(self):
        parts = []
        parts.append("代理: %s" % (self.proxy or ("环境变量" if self.use_env_proxy else "直连")))
        if self.insecure:
            parts.append("TLS 校验: 已关闭")
        if self.ca_bundle:
            parts.append("CA: %s" % self.ca_bundle)
        parts.append("可用传输: %s" % ", ".join(self.available()))
        return " | ".join(parts)

    @staticmethod
    def available():
        stacks = ["urllib"]
        try:
            import requests  # noqa: F401
            stacks.append("requests")
        except Exception:
            pass
        if shutil.which("curl"):
            stacks.append("curl")
        return stacks

    # -- transports -----------------------------------------------------
    def _urllib_send(self, method, url, body, headers, timeout):
        request = urllib.request.Request(url, data=body, method=method,
                                         headers=headers or {})
        opener = urllib.request.build_opener(
            self._proxy_handler,
            urllib.request.HTTPSHandler(context=self._ssl_context),
        )
        try:
            with opener.open(request, timeout=timeout) as response:
                return Response(int(getattr(response, "status", 200) or 200),
                                dict(response.headers.items()),
                                response.read())
        except urllib.error.HTTPError as exc:
            try:
                payload = exc.read()
            except Exception:
                payload = b""
            try:
                head = dict(exc.headers.items())
            except Exception:
                head = {}
            return Response(int(exc.code), head, payload)

    def _requests_send(self, method, url, body, headers, timeout):
        import requests

        session = requests.Session()
        session.trust_env = bool(self.use_env_proxy or self.proxy)
        if self.proxy:
            session.proxies = {"http": self.proxy, "https": self.proxy}
        if self.insecure:
            session.verify = False
        elif self.ca_bundle:
            session.verify = self.ca_bundle
        try:
            response = session.request(method, url, data=body, headers=headers or {},
                                       timeout=timeout, allow_redirects=True)
            return Response(int(response.status_code), dict(response.headers),
                            response.content)
        except Exception as exc:
            _log_error("requests_error", method, url, error=str(exc))
            raise

    def _curl_send(self, method, url, body, headers, timeout):
        curl = shutil.which("curl")
        if not curl:
            raise RuntimeError("curl 不可用")
        handle, target = tempfile.mkstemp(prefix="oneclick_", suffix=".bin")
        os.close(handle)
        try:
            command = [curl, "-sS", "-L", "-o", target,
                       "--max-time", str(max(1, int(timeout))),
                       "-w", "%{http_code}", "-X", method]
            for key, value in (headers or {}).items():
                command += ["-H", "%s: %s" % (key, value)]
            # Never wait for "100 Continue": some gateways answer the
            # multipart upload with an error instead.
            command += ["-H", "Expect:"]
            if self.proxy:
                command += ["--proxy", self.proxy]
            elif not self.use_env_proxy:
                command += ["--noproxy", "*"]
            if self.insecure:
                command += ["-k"]
            elif self.ca_bundle:
                command += ["--cacert", self.ca_bundle]
            if body is not None:
                command += ["--data-binary", "@-"]
            command.append(url)
            process = subprocess.run(command, input=body,
                                     stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE,
                                     timeout=timeout + 20)
            status = 0
            text = process.stdout.decode("ascii", "replace").strip()
            if text and text[-3:].isdigit():
                status = int(text[-3:])
            if process.returncode != 0:
                detail = process.stderr.decode("utf-8", "replace").strip()[:200]
                raise RuntimeError("curl 退出码 %s %s" % (process.returncode, detail))
            with open(target, "rb") as fh:
                payload = fh.read()
            return Response(status, {}, payload)
        finally:
            try:
                os.unlink(target)
            except Exception:
                pass

    # -- public ----------------------------------------------------------
    def send(self, method, url, body=None, headers=None, timeout=None,
             attempts=1):
        """Perform the request; returns a Response for any HTTP status.

        Only transport level failures (DNS / TCP / TLS / timeout) fall
        through to the next stack -- an HTTP error is returned as-is so the
        caller can show the server's message.
        """
        method = str(method or "GET").upper()
        timeout = float(timeout or self.timeout)
        errors = []
        for name, sender in (("urllib", self._urllib_send),
                             ("requests", self._requests_send),
                             ("curl", self._curl_send)):
            if name == "requests":
                try:
                    import requests  # noqa: F401
                except Exception:
                    continue
            if name == "curl" and not shutil.which("curl"):
                continue
            for attempt in range(max(1, int(attempts))):
                try:
                    return sender(method, url, body, headers, timeout)
                except Exception as exc:
                    errors.append("%s: %s" % (name, str(exc)[:160]))
                    _log_error("transport_error", method, url,
                               transport=name, attempt=attempt + 1,
                               error=str(exc), max_timeout=timeout)
                    if attempt + 1 < max(1, int(attempts)):
                        continue
        raise TransportError("; ".join(errors) or "没有可用的 HTTP 传输")
