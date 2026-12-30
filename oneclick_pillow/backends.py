"""Image backends.

The original project talks to a licensed relay (`gpt-image-2.6-cdn`) through
`listing_image_direct` / `listing_image_upstream`. That relay needs a
customer-scoped key this standalone tool cannot ship with, so this module
offers several interchangeable backends behind one interface:

  OpenAICompatBackend  any OpenAI-compatible /v1/images endpoint
                        (generations + edits, sync or async task polling)
  HunyuanBackend        the local WorkBuddy skill `hunyuan-image-nowm`
  CommandBackend        any external CLI that writes a PNG (e.g. a local
                        diffusion runner)
  MockBackend           deterministic placeholder images, no network, no cost

`generate(prompt, ref_bytes=None)` returns raw PNG bytes. `ref_bytes` present
means "edit this reference image" (stage 2); absent means "text to image"
(stage 1).
"""

import base64
import json
import logging
import os
import random
import re
import subprocess
import sys
import time
import urllib.parse
import uuid
import zlib

from .prompts import _avoid_terms
from .transport import (
    BROWSER_UA, IMAGE_ACCEPT, Response, Transport, TransportError,
    looks_like_image,
)

log = logging.getLogger("oneclick.backends")


class ImageError(RuntimeError):
    def __init__(self, message, code="error", retryable=False, accepted=False):
        super().__init__(message)
        self.code = code
        self.retryable = retryable
        self.accepted = accepted


# ---------------------------------------------------------------------------
# URL normalisation
# ---------------------------------------------------------------------------

# The upstream relay is reached at "<base>/images/generations" and
# "<base>/images/edits" (listing_image_upstream.py:228).  The base therefore
# has to be the API root -- e.g. https://host/v1 -- and must NOT be rewritten.
#
# Users however routinely paste one of:
#   https://host/v1/chat/completions   (a full endpoint, not a root)
#   https://host/v1/images/generations (ditto)
#   https://host                       (no version segment)
# so the base is normalised instead of blindly suffixed with "/v1".
_KNOWN_ENDPOINTS = (
    "/images/generations",
    "/images/edits",
    "/chat/completions",
)


def normalize_base(base):
    """Return the API root for a user supplied base URL.

    Strips a trailing known endpoint, then guarantees exactly one version
    segment.  "https://host/v1/chat/completions" -> "https://host/v1" and
    "https://host" -> "https://host/v1".
    """
    text = str(base or "").strip().rstrip("/")
    if not text:
        return ""
    lower = text.lower()
    for endpoint in _KNOWN_ENDPOINTS:
        if lower.endswith(endpoint):
            text = text[: -len(endpoint)].rstrip("/")
            break
    if not re.search(r"/v\d+(?:[a-z0-9]+)?$", text, re.IGNORECASE):
        text += "/v1"
    return text


def join_url(base, path):
    """Join an API root and an endpoint path (mirrors upstream _url()).

    An absolute path (http:// or https://) is used verbatim so a fully
    qualified endpoint can be configured.
    """
    text = str(path or "")
    if text.lower().startswith("http://") or text.lower().startswith("https://"):
        return text
    return base.rstrip("/") + "/" + text.lstrip("/")


# ---------------------------------------------------------------------------
# OpenAI-compatible backend
# ---------------------------------------------------------------------------

class OpenAICompatBackend:
    """Talk to any OpenAI-compatible image API.

    Endpoint contract (same shape the original relay uses):
      POST {base}/images/generations   -> {"data":[{"b64_json"|"url"}]}  or {"request_id":...}
      POST {base}/images/edits          -> multipart or {"images":[{"image_url":...}]}
      GET  {base}/images/tasks/{id}     -> {"status":"completed","url"|"b64_json"}
    """

    name = "openai-compat"

    def __init__(self, base="", api_key="", model="gpt-image-1", timeout=300.0,
                 poll_min=1.0, poll_max=2.0, size="1024x1024", quality="medium",
                 output_format="png", upload_reference=True, endpoint="",
                 proxy="", use_env_proxy=True, insecure=False, ca_bundle="",
                 download_retries=3, response_format="b64_json", upload_base="",
                 resolution="", aspect_ratio=""):
        self.base = normalize_base(base)
        if not self.base:
            raise ImageError("未配置图像 API 地址 (base)", code="config")
        self.api_key = str(api_key or "").strip()
        self.model = str(model or "gpt-image-1").strip()
        self.timeout = float(timeout)
        self.poll_min = float(poll_min)
        self.poll_max = float(poll_max)
        self.size = size
        self.quality = quality
        self.output_format = output_format
        self.upload_reference = upload_reference
        # Optional override of the GENERATION endpoint only. Edits always use
        # /images/edits (a single override used to wrongly redirect both).
        self.endpoint = str(endpoint or "").strip()
        self.download_retries = max(1, int(download_retries or 3))

        # "b64_json" is the default on purpose: the image bytes then arrive
        # inside the JSON reply and no second connection to a separate CDN
        # host is needed -- that second hop is where macOS Python raises
        # "Connection reset by peer". Gateways that ignore b64_json still get
        # a URL back, which the code downloads as a fallback.
        self.response_format = str(response_format or "b64_json").strip().lower()
        if self.response_format not in ("b64_json", "url"):
            self.response_format = "b64_json"

        # Some gateways serve the public, Key-less reference upload on a
        # DIFFERENT host from generation (magic-art calls it UPLOAD_BASE_URL).
        # When configured, stage 2 uploads there first and sends the returned
        # URL in images[].image_url. Empty means keep the multipart path.
        self.upload_base = normalize_base(upload_base) if upload_base else ""
        self.resolution = str(resolution or "").strip()
        self.aspect_ratio = str(aspect_ratio or "").strip()
        self._last_headers = {}

        self.transport = Transport(timeout=self.timeout, proxy=proxy,
                                   use_env_proxy=use_env_proxy,
                                   insecure=insecure, ca_bundle=ca_bundle)

    # -- low level -------------------------------------------------------
    def _headers(self, content_type="application/json"):
        headers = {"Accept": "application/json", "User-Agent": BROWSER_UA}
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        if content_type:
            headers["Content-Type"] = content_type
        return headers

    def _url(self, path):
        return join_url(self.base, path)

    def _open(self, method, url, body, headers, timeout):
        """Send a request and return (payload dict, status)."""
        try:
            response = self.transport.send(method, url, body=body,
                                           headers=headers, timeout=timeout)
        except TransportError as exc:
            log.error("图像 API 传输失败 %s: %s", url, exc)
            raise ImageError("图像 API 请求失败: %s" % str(exc)[:300],
                             code="net", retryable=True)
        raw = response.body
        status = response.status
        if status >= 400:
            detail = ""
            try:
                parsed = json.loads(raw.decode("utf-8", "replace"))
                detail = parsed.get("error") if isinstance(parsed, dict) else ""
                if isinstance(detail, dict):
                    detail = detail.get("message") or detail.get("code") or ""
                detail = str(detail or raw.decode("utf-8", "replace")[:300])
            except Exception:
                detail = raw.decode("utf-8", "replace")[:300]
            message = ("图像 API 返回 HTTP %s（请求地址 %s）: %s"
                       % (status, url, detail))
            log.error("图像 API HTTP %s %s -> %s", status, url, detail[:300])
            retryable = status in (408, 409, 429, 500, 502, 503, 504)
            raise ImageError(message, code="http_%s" % status, retryable=retryable)
        try:
            payload = json.loads(raw.decode("utf-8", "replace"))
        except Exception:
            raise ImageError("图像 API 返回了非 JSON 内容", code="bad_reply")
        if not isinstance(payload, dict):
            raise ImageError("图像 API 返回了非对象 JSON", code="bad_reply")
        return payload, status

    def probe(self, url, accept=""):
        """GET a URL without spending money; returns (status, detail).

        Used by the web UI to verify the API root and key before the first
        real generation, so a wrong base URL is reported as such.  Pass
        ``accept`` to probe an image URL with image-friendly headers.
        """
        headers = self._headers(None)
        if accept:
            headers["Accept"] = accept
        try:
            response = self.transport.send("GET", url, headers=headers,
                                           timeout=15)
        except TransportError as exc:
            return 0, str(exc)[:200]
        detail = ""
        if response.status >= 400:
            detail = response.body.decode("utf-8", "replace")[:160]
        return response.status, detail or "ok"

    @staticmethod
    def _extract_b64(payload):
        data = payload.get("data")
        if isinstance(data, list):
            for row in data:
                if isinstance(row, dict) and row.get("b64_json"):
                    return str(row["b64_json"])
        if payload.get("b64_json"):
            return str(payload["b64_json"])
        return ""

    @staticmethod
    def _extract_url(payload):
        data = payload.get("data")
        if isinstance(data, list):
            for row in data:
                if isinstance(row, dict) and row.get("url"):
                    return str(row["url"])
        for key in ("url", "result_url", "image_url"):
            if payload.get(key):
                return str(payload[key])
        return ""

    @staticmethod
    def _extract_request_id(payload):
        # magic-art returns request_id at the top level and also in the
        # X-Request-Id header; older relays used id / task_id.
        for key in ("request_id", "id", "task_id"):
            if payload.get(key):
                return str(payload[key])
        return ""

    @staticmethod
    def _decode_b64(text):
        """Decode a b64_json field, tolerating a data-URL prefix."""
        value = str(text or "").strip()
        if value.startswith("data:"):
            value = value.split(",", 1)[-1]
        try:
            return base64.b64decode(value, validate=True)
        except Exception:
            raise ImageError("图像 API 返回的 base64 无效", code="bad_reply")

    def _status_url(self, reply, task_id):
        """Where to poll for an async task.

        Honour an absolute status_url from the reply (magic-art returns one),
        otherwise build the conventional path under the same base -- the
        task must be queried through the same entry that created it.
        """
        given = str(reply.get("status_url") or "").strip()
        if given:
            return join_url(self.base, given)
        return self._url("/images/tasks/" + urllib.parse.quote(task_id, safe=""))

    def _await_task(self, reply, deadline):
        """Poll an async task until it completes, returning raw image bytes."""
        while True:
            if time.monotonic() >= deadline:
                raise ImageError("图像生成超时", code="timeout",
                                 retryable=True, accepted=True)
            query_headers = self._headers(None)
            state, _ = self._open(
                "GET", self._status_url(reply, self._extract_request_id(reply)),
                None, query_headers,
                min(20.0, max(5.0, deadline - time.monotonic())),
            )
            raw_status = str(
                state.get("status") or state.get("state") or ""
            ).lower()
            if raw_status in ("completed", "complete", "succeeded", "success"):
                b64 = self._extract_b64(state)
                if b64:
                    return self._decode_b64(b64)
                url = self._extract_url(state)
                if url:
                    return self._download(url, deadline)
                raise ImageError("任务已完成但未返回图片", code="bad_reply",
                                 accepted=True)
            if raw_status in ("failed", "error", "cancelled", "canceled"):
                raise ImageError(
                    "图像生成失败: %s" % str(state.get("error") or "")[:200],
                    code="upstream", accepted=True,
                )
            time.sleep(min(random.uniform(self.poll_min, self.poll_max),
                           max(0.05, deadline - time.monotonic())))

    def _upload_public(self, raw, deadline):
        """Upload a reference to the Key-less public endpoint.

        magic-art (and similar gateways) expose POST /v1/images/uploads on a
        separate host. It needs no Authorization and returns a public URL to
        put in images[].image_url. Returns "" if the gateway does not support
        it, so the caller can fall back to multipart editing.
        """
        if not self.upload_base:
            return ""
        if not self.upload_reference:
            return ""
        endpoint = join_url(self.upload_base, "/images/uploads")
        content_type = "image/png" if bytes(raw).startswith(b"\x89PNG") else "image/jpeg"
        ext = "png" if content_type == "image/png" else "jpg"
        # Deliberately no Authorization header: public upload must not leak
        # the generation Key to a different host.
        headers = {"Accept": "application/json", "User-Agent": BROWSER_UA,
                   "Content-Type": content_type}
        try:
            reply, _ = self._open(
                "POST", endpoint, bytes(raw), headers,
                min(60.0, max(5.0, deadline - time.monotonic())),
            )
        except ImageError:
            return ""
        url = str(reply.get("url") or "")
        if not url and isinstance(reply.get("data"), dict):
            url = str(reply["data"].get("url") or "")
        state = str(reply.get("state") or "").lower()
        if state and state not in ("ready", "completed", "ok", "success"):
            return ""
        return url

    def _download(self, url, deadline):
        """Fetch the generated image from `url`.

        The CDN host is a different machine from the API host and is the
        usual place where things break: the macOS system Python resets the
        TLS handshake (Errno 54) while curl or requests get through.  Every
        transport therefore sends the same request and the first one that
        returns a valid image wins.
        """
        headers = {
            "Accept": IMAGE_ACCEPT,
            "User-Agent": BROWSER_UA,
            "Accept-Language": "en-US,en;q=0.9",
        }
        last = ""
        for attempt in range(1, self.download_retries + 1):
            remaining = deadline - time.monotonic()
            if remaining <= 1:
                break
            timeout = min(60.0, max(5.0, remaining))
            try:
                response = self.transport.send("GET", url, headers=headers,
                                               timeout=timeout,
                                               attempts=1)
            except TransportError as exc:
                last = str(exc)[:300]
                if attempt < self.download_retries:
                    time.sleep(min(3.0, 0.8 * attempt))
                continue
            if response.status >= 400:
                raise ImageError(
                    "下载图片失败: HTTP %s（%s）" % (response.status, url),
                    code="download", retryable=False)
            raw = response.body
            if not raw:
                last = "空响应"
            elif not looks_like_image(raw):
                # The CDN answered with an HTML error page or a JSON blob.
                detail = response.body[:120].decode("utf-8", "replace")
                raise ImageError(
                    "下载图片失败: 返回的不是图片 (%s) %s" % (response.content_type, detail),
                    code="download", retryable=False)
            else:
                return raw
        raise ImageError("下载图片失败: %s（%s）" % (last or "未知错误", url),
                         code="download", retryable=True)

    def _multipart(self, payload, raw, content_type, filename, file_field="image"):
        boundary = "----oneclick%s" % uuid.uuid4().hex
        parts = []
        for key, value in payload.items():
            parts.append(("--%s\r\n" % boundary).encode())
            parts.append(('Content-Disposition: form-data; name="%s"\r\n\r\n' % key).encode())
            parts.append(("%s\r\n" % value).encode())
        parts.append(("--%s\r\n" % boundary).encode())
        parts.append(
            ('Content-Disposition: form-data; name="%s"; filename="%s"\r\n' % (file_field, filename)).encode()
        )
        parts.append(("Content-Type: %s\r\n\r\n" % content_type).encode())
        parts.append(bytes(raw))
        parts.append(("\r\n--%s--\r\n" % boundary).encode())
        return b"".join(parts), "multipart/form-data; boundary=%s" % boundary

    # -- public ----------------------------------------------------------
    def generate(self, prompt, ref_bytes=None, request_id=""):
        deadline = time.monotonic() + self.timeout
        request_id = str(request_id or "oneclick-" + uuid.uuid4().hex)

        payload = {
            "model": self.model,
            "prompt": str(prompt),
            "n": 1,
            "size": self.size,
            "quality": self.quality,
            "output_format": self.output_format,
            "response_format": self.response_format,
        }
        if self.resolution:
            payload["resolution"] = self.resolution
        if self.aspect_ratio:
            payload["aspect_ratio"] = self.aspect_ratio

        use_public_url = False
        public_url = ""
        if ref_bytes:
            # Stage 2. Prefer the separate public-upload endpoint when given:
            # bytes go to the upload host, and edits receives a JSON image URL
            # (magic-art's recommended shape). Fall back to multipart when the
            # gateway has no such endpoint.
            public_url = self._upload_public(ref_bytes, deadline)
            use_public_url = bool(public_url)

        if use_public_url:
            endpoint = self._url("/images/edits")
            payload["images"] = [{"image_url": public_url}]
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            content_type = "application/json"
        elif ref_bytes:
            endpoint = self._url("/images/edits")
            content_type = "image/png" if bytes(ref_bytes).startswith(b"\x89PNG") else "image/jpeg"
            extension = "png" if content_type == "image/png" else "jpg"
            body, content_type = self._multipart(
                payload, bytes(ref_bytes), content_type, "reference." + extension
            )
        else:
            endpoint = self._url(self.endpoint or "/images/generations")
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            content_type = "application/json"

        headers = self._headers(content_type)
        headers["Idempotency-Key"] = request_id[:200]
        reply, _status = self._open(
            "POST", endpoint, body, headers,
            min(180.0, max(5.0, deadline - time.monotonic())),
        )

        # Bytes in the reply win: it means no second CDN connection is needed.
        b64 = self._extract_b64(reply)
        if b64:
            raw = self._decode_b64(b64)
        else:
            url = self._extract_url(reply)
            if url:
                raw = self._download(url, deadline)
            elif self._extract_request_id(reply):
                raw = self._await_task(reply, deadline)
            else:
                raise ImageError("图像 API 未返回图片或任务 ID",
                                 code="bad_reply", accepted=True)

        if not raw or len(raw) < 256:
            raise ImageError("图片数据不完整", code="bad_reply")
        return raw


# ---------------------------------------------------------------------------
# Vision title generation (chat completions with the first image)
# ---------------------------------------------------------------------------

def _extract_chat_text(payload):
    """Pull the assistant text out of an OpenAI-style chat reply.

    Tolerates ``content`` being a plain string or a list of parts (some
    relays wrap even text in a list), and a couple of non-standard fields.
    """
    if not isinstance(payload, dict):
        return ""
    choices = payload.get("choices")
    if isinstance(choices, list) and choices:
        first = choices[0]
        if isinstance(first, dict):
            msg = first.get("message")
            if isinstance(msg, dict):
                content = msg.get("content")
                if isinstance(content, str):
                    return content
                if isinstance(content, list):
                    parts = []
                    for part in content:
                        if isinstance(part, dict):
                            if part.get("type") == "text" and part.get("text"):
                                parts.append(str(part["text"]))
                            elif part.get("text"):
                                parts.append(str(part["text"]))
                    return "".join(parts)
            if isinstance(first.get("text"), str):
                return first["text"]
    if isinstance(payload.get("output"), str):
        return payload["output"]
    return ""


def generate_vision_title(config, image_bytes, category="pillow-shape", timeout=120):
    """Ask a vision chat model to title the product from its first image.

    Reuses the image backend's base / api_key / proxy so a single relay
    config covers both generation and titling. ``title_model`` selects the
    chat model (e.g. ``gpt-4o``); it defaults to ``gpt-4o`` when unset.
    Returns the raw model text; the caller cleans/validates it with
    ``titles``. Raises ``ImageError`` on any network / protocol problem so
    the pipeline can fall back to the template title.
    """
    from . import titles

    config = dict(config or {})
    base = normalize_base(config.get("base") or "")
    if not base:
        raise ImageError("未配置 API 地址 (base)，无法生成标题", code="config")
    api_key = str(config.get("api_key") or "").strip()
    model = str(config.get("title_model") or "gpt-4o").strip() or "gpt-4o"
    # Image-only models (gpt-image-*, dall-e-*, seedream, ...) have no
    # /chat/completions vision endpoint; fail fast with an actionable
    # message instead of a bare HTTP 400 from the relay.
    low = model.lower()
    if any(t in low for t in ("image", "dall", "seedream", "cogview", "kolors", "midjourney")):
        raise ImageError(
            "标题模型 '%s' 是图像生成模型，不支持 /chat/completions 视觉接口。"
            "请在「标题模型」改填视觉/多模态模型（如 gpt-4o、qwen-vl-max），或关闭 AI 标题。" % model,
            code="config")
    timeout = float(config.get("timeout", timeout) or timeout)

    system, user = titles.title_prompt(
        category,
        custom_user=config.get("title_prompt_user", "") or "",
        custom_system=config.get("title_prompt_system", "") or "",
    )
    data_url = "data:image/png;base64," + base64.b64encode(bytes(image_bytes)).decode("ascii")
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": [
                {"type": "text", "text": user},
                {"type": "image_url", "image_url": {"url": data_url}},
            ]},
        ],
        "max_tokens": int(config.get("title_max_tokens", 400) or 400),
        "temperature": float(config.get("title_temperature", 0.7) or 0.7),
    }
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "User-Agent": BROWSER_UA,
    }
    if api_key:
        headers["Authorization"] = "Bearer " + api_key

    transport = Transport(
        timeout=timeout,
        proxy=config.get("proxy", ""),
        use_env_proxy=bool(config.get("use_env_proxy", True)),
        insecure=bool(config.get("insecure", False)),
        ca_bundle=config.get("ca_bundle", ""),
    )
    try:
        response = transport.send("POST", join_url(base, "/chat/completions"),
                                  body=body, headers=headers,
                                  timeout=min(timeout, 180.0))
    except TransportError as exc:
        raise ImageError("标题模型请求失败: %s" % str(exc)[:300],
                         code="net", retryable=True)
    raw = response.body
    status = response.status
    if status >= 400:
        detail = ""
        try:
            parsed = json.loads(raw.decode("utf-8", "replace"))
            err = parsed.get("error") if isinstance(parsed, dict) else ""
            if isinstance(err, dict):
                detail = err.get("message") or err.get("code") or ""
            detail = str(detail or raw.decode("utf-8", "replace")[:300])
        except Exception:
            detail = raw.decode("utf-8", "replace")[:300]
        raise ImageError("标题模型返回 HTTP %s: %s" % (status, detail),
                         code="http_%s" % status)
    try:
        payload_reply = json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        raise ImageError("标题模型返回了非 JSON 内容", code="bad_reply")
    text = _extract_chat_text(payload_reply).strip()
    if not text:
        raise ImageError("标题模型未返回文本内容", code="bad_reply")
    return text


def chat_text(config, system, user, model=None, max_tokens=2000,
              temperature=0.9, timeout=180):
    """Plain text /chat/completions call on the configured relay.

    Reuses base / api_key / proxy from the image backend config. Returns the
    model's text. Raises ImageError with an actionable message on failure.
    """
    config = dict(config or {})
    base = normalize_base(config.get("base") or "")
    if not base:
        raise ImageError("未配置 API 地址 (base)，无法调用文本模型", code="config")
    model = str(model or config.get("title_model") or "gpt-4o").strip() or "gpt-4o"
    low = model.lower()
    if any(t in low for t in ("image", "dall", "seedream", "cogview", "kolors", "midjourney")):
        raise ImageError(
            "模型 '%s' 是图像生成模型，不支持 /chat/completions。"
            "请填文本模型（如 gpt-4o、gpt-4.1、qwen-plus）。" % model,
            code="config")
    api_key = str(config.get("api_key") or "").strip()
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "max_tokens": int(max_tokens),
        "temperature": float(temperature),
    }
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "User-Agent": BROWSER_UA,
    }
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    transport = Transport(
        timeout=float(timeout),
        proxy=config.get("proxy", ""),
        use_env_proxy=bool(config.get("use_env_proxy", True)),
        insecure=bool(config.get("insecure", False)),
        ca_bundle=config.get("ca_bundle", ""),
    )
    try:
        response = transport.send("POST", join_url(base, "/chat/completions"),
                                  body=body, headers=headers, timeout=float(timeout))
    except TransportError as exc:
        raise ImageError("文本模型请求失败: %s" % str(exc)[:300],
                         code="net", retryable=True)
    raw = response.body
    if response.status >= 400:
        detail = raw.decode("utf-8", "replace")[:300]
        try:
            parsed = json.loads(detail)
            err = parsed.get("error") if isinstance(parsed, dict) else ""
            if isinstance(err, dict):
                detail = err.get("message") or err.get("code") or detail
        except Exception:
            pass
        raise ImageError("文本模型返回 HTTP %s: %s" % (response.status, detail),
                         code="http_%s" % response.status)
    try:
        reply = json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        raise ImageError("文本模型返回了非 JSON 内容", code="bad_reply")
    text = _extract_chat_text(reply).strip()
    if not text:
        raise ImageError("文本模型未返回文本内容", code="bad_reply")
    return text


_THEME_SYSTEM = (
    "You are a product-design planner for shaped die-cut printed throw pillows. "
    "Reply with ONE JSON array only, no prose, no markdown fences. "
    "Each element is an object with exactly these keys: "
    "name (short Chinese theme name), subject (English, ONE recognizable printed subject, "
    "no brands, no readable text, no copyrighted characters), "
    "kind (exactly \"animal\" for a living creature, otherwise \"object\"), "
    "style (short English print style phrase), palette (short English colour phrase), "
    "pose (short English pose / composition phrase), "
    "ambience (short English home-interior scene phrase). "
    "Every item must be distinct in subject, style, palette and pose."
)


def _strip_json_array(text):
    text = str(text or "").strip()
    if text.startswith("```"):
        text = text.split("```")[1] if "```" in text[3:] else text.strip("`")
        text = text[text.find("["):] if "[" in text else text
    start, end = text.find("["), text.rfind("]")
    if start < 0 or end <= start:
        raise ImageError("主题模型未返回 JSON 数组", code="bad_reply")
    try:
        data = json.loads(text[start:end + 1])
    except Exception as exc:
        raise ImageError("主题模型 JSON 解析失败: %s" % str(exc)[:200], code="bad_reply")
    if not isinstance(data, list):
        raise ImageError("主题模型返回的不是数组", code="bad_reply")
    return data


THEME_MAX_COUNT = 400
# 每批条数：主题 JSON 约 100 tokens/条，一次请求太多会被输出长度截断，
# 超过一批时按批请求再去重累积。
THEME_BATCH_SIZE = 60


def generate_theme_ideas(config, group_name, count=50, model=None, timeout=240, avoid=""):
    """Ask the text model for N concrete themes under a user-defined group.

    ``avoid`` 是用户填写的禁止词（中文或英文，逗号分隔），主题主体、风格、
    配色、姿态与场景都不得涉及这些内容。
    """
    count = max(1, min(int(count or 50), THEME_MAX_COUNT))
    group_name = str(group_name or "").strip() or "创意抱枕"
    avoid = str(avoid or "").strip()
    avoid_text = ""
    terms = _avoid_terms(avoid)
    if terms:
        avoid_text = ("必须避免以下内容，主题主体、风格、配色、姿态、场景均不得出现：%s；"
                      % "、".join(terms))
    items = []
    seen = set()
    while len(items) < count:
        batch = min(THEME_BATCH_SIZE, count - len(items))
        extra = ""
        if items:
            extra = "这是续写的一批，题材方向要比前面更大胆、更新颖，不要重复常见套路；"
        user = (
            "主题组：%s。请给出 %d 个互不重复的具体主题，适合印在异形抱枕上；"
            "风格、配色、姿态、场景氛围都要有变化；不要品牌、不要可读文字、不要版权角色；"
            "%s%s"
            "subject 用英文描述单一可识别主体。"
            % (group_name, batch, avoid_text, extra)
        )
        try:
            text = chat_text(config, _THEME_SYSTEM, user, model=model,
                             max_tokens=min(16000, 220 * batch), temperature=0.95,
                             timeout=timeout)
            rows = _strip_json_array(text)
        except ImageError:
            if items:
                break
            raise
        added = 0
        for row in rows:
            if not isinstance(row, dict):
                continue
            item = {
                "name": str(row.get("name") or "").strip()[:40],
                "subject": str(row.get("subject") or "").strip()[:300],
                "kind": "animal" if str(row.get("kind") or "").strip().lower() == "animal" else "object",
                "style": str(row.get("style") or "").strip()[:200],
                "palette": str(row.get("palette") or "").strip()[:200],
                "pose": str(row.get("pose") or "").strip()[:200],
                "ambience": str(row.get("ambience") or "").strip()[:200],
            }
            if not item["subject"]:
                continue
            key = item["subject"].lower()
            if key in seen:
                continue
            seen.add(key)
            item["name"] = item["name"] or item["subject"][:24]
            items.append(item)
            added += 1
            if len(items) >= count:
                break
        if not added:
            break
    if not items:
        raise ImageError("主题模型没有返回可用主题", code="bad_reply")
    return items[:count]


# ---------------------------------------------------------------------------
# Local WorkBuddy skill backend (hunyuan-image-nowm)
# ---------------------------------------------------------------------------

HUNYUAN_SCRIPT = os.path.join(
    os.path.expanduser("~"), ".workbuddy", "skills", "hunyuan-image-nowm", "scripts", "hunyuan_nowm.py"
)


class HunyuanBackend:
    """Use the local `hunyuan-image-nowm` skill.

    The token must be supplied by the caller (the skill expects a fresh
    credential per call and forbids caching it in files or argv).
    """

    name = "hunyuan"

    def __init__(self, script=HUNYUAN_SCRIPT, timeout=300.0):
        self.script = script
        self.timeout = timeout

    def available(self):
        return os.path.isfile(self.script)

    def generate(self, prompt, ref_bytes=None, request_id="", token=None):
        if not self.available():
            raise ImageError("未找到本地混元脚本: %s" % self.script, code="config")
        if not token:
            raise ImageError("缺少混元凭证 (tempToken / JWT)", code="auth")

        out_dir = os.environ.get("ONECLICK_TMP") or os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "_tmp"
        )
        os.makedirs(out_dir, exist_ok=True)

        cmd = [sys.executable, self.script, prompt]
        if ref_bytes:
            ref_path = os.path.join(out_dir, "ref_%s.png" % uuid.uuid4().hex)
            with open(ref_path, "wb") as fh:
                fh.write(bytes(ref_bytes))
            cmd += ["--image", ref_path, "--fidelity", "0.9"]
        cmd += ["--resolution", "1k", "--output-dir", out_dir, "--token-stdin"]

        try:
            proc = subprocess.run(
                cmd,
                input=(str(token)).encode("utf-8"),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=self.timeout,
            )
        except subprocess.TimeoutExpired:
            raise ImageError("混元生图超时", code="timeout", retryable=True, accepted=True)

        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", "replace")[-300:]
            raise ImageError("混元生图失败: %s" % err, code="backend")

        try:
            payload = json.loads(proc.stdout.decode("utf-8", "replace").strip() or "{}")
        except Exception:
            raise ImageError("混元返回了非 JSON 内容", code="bad_reply")

        local_path = ""
        images = payload.get("images")
        if isinstance(images, list) and images:
            first = images[0]
            if isinstance(first, dict):
                local_path = str(first.get("local_path") or "")
        if not local_path:
            local_path = str(payload.get("local_path") or payload.get("result_url") or "")
        if not local_path or not os.path.isfile(local_path):
            raise ImageError("混元未产出图片文件", code="bad_reply")

        with open(local_path, "rb") as fh:
            return fh.read()


# ---------------------------------------------------------------------------
# External command backend
# ---------------------------------------------------------------------------

class CommandBackend:
    """Run an external command; it receives the prompt on stdin and must write
    a PNG to stdout (or to the path in ONECLICK_OUTPUT)."""

    name = "command"

    def __init__(self, command="", timeout=300.0, output_path=""):
        self.command = str(command or "").strip()
        self.timeout = float(timeout)
        self.output_path = output_path

    def generate(self, prompt, ref_bytes=None, request_id=""):
        if not self.command:
            raise ImageError("未配置外部命令", code="config")
        out_path = self.output_path or os.path.join(
            os.environ.get("ONECLICK_TMP") or os.path.dirname(os.path.abspath(__file__)),
            "cmd_%s.png" % uuid.uuid4().hex,
        )
        env = dict(os.environ)
        env["ONECLICK_OUTPUT"] = out_path
        env["ONECLICK_PROMPT_FILE"] = out_path + ".txt"
        with open(env["ONECLICK_PROMPT_FILE"], "w", encoding="utf-8") as fh:
            fh.write(prompt)
        try:
            subprocess.run(self.command, shell=True, env=env, timeout=self.timeout,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except subprocess.TimeoutExpired:
            raise ImageError("外部命令超时", code="timeout", retryable=True)
        if not os.path.isfile(out_path):
            raise ImageError("外部命令未产出图片", code="bad_reply")
        with open(out_path, "rb") as fh:
            return fh.read()


# ---------------------------------------------------------------------------
# Mock backend (offline, no cost)
# ---------------------------------------------------------------------------

class MockBackend:
    """Deterministic placeholder images.

    Used by `--mock` so the whole pipeline (prompt build, compositing,
    badges, size sheet, multiview, naming, titles) can be exercised without
    touching a paid API.
    """

    name = "mock"

    def generate(self, prompt, ref_bytes=None, request_id=""):
        from PIL import Image, ImageDraw

        text = str(prompt or "")
        # Hash the WHOLE prompt plus the reference so different scene slots
        # produce visibly different placeholders (the first 400 chars of every
        # scene prompt share the same prefix and would collide).
        # zlib.crc32 is used instead of hash(): PYTHONHASHSEED randomises
        # str hashing per process, so hash() would not be reproducible.
        seed = zlib.crc32((text + "|" + str(len(ref_bytes or b""))).encode("utf-8")) % (10 ** 6)
        rng = random.Random(seed)
        width = height = 1024
        background = (255, 255, 255)
        image = Image.new("RGB", (width, height), background)
        draw = ImageDraw.Draw(image)
        # A soft rounded blob standing in for the die-cut cushion.
        cx, cy = width // 2, height // 2
        radius = int(min(width, height) * rng.uniform(0.33, 0.40))
        color = (
            rng.randint(90, 235),
            rng.randint(90, 235),
            rng.randint(90, 235),
        )
        draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=color)
        # Two dots to suggest eyes so the mock is visually distinguishable.
        eye = max(6, radius // 14)
        draw.ellipse([cx - radius // 3 - eye, cy - radius // 5, cx - radius // 3 + eye, cy - radius // 5 + 2 * eye], fill=(30, 30, 30))
        draw.ellipse([cx + radius // 3 - eye, cy - radius // 5, cx + radius // 3 + eye, cy - radius // 5 + 2 * eye], fill=(30, 30, 30))
        draw.text((24, 24), "MOCK  %s" % (request_id or "")[:24], fill=(120, 120, 120))
        from io import BytesIO
        buffer = BytesIO()
        image.save(buffer, "PNG")
        return buffer.getvalue()


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------

def build_backend(config=None):
    """Create a backend from a config dict.

    kind: openai-compat | hunyuan | command | mock
    """
    config = dict(config or {})
    kind = str(config.get("kind") or "mock").strip().lower()
    if kind in ("openai", "openai-compat", "openai_compat"):
        return OpenAICompatBackend(
            base=config.get("base", ""),
            api_key=config.get("api_key", ""),
            model=config.get("model", "gpt-image-1"),
            timeout=float(config.get("timeout", 300)),
            size=config.get("size", "1024x1024"),
            quality=config.get("quality", "medium"),
            output_format=config.get("output_format", "png"),
            endpoint=config.get("endpoint", ""),
            proxy=config.get("proxy", ""),
            use_env_proxy=bool(config.get("use_env_proxy", True)),
            insecure=bool(config.get("insecure", False)),
            ca_bundle=config.get("ca_bundle", ""),
            download_retries=int(config.get("download_retries", 3)),
            response_format=config.get("response_format", "b64_json"),
            upload_base=config.get("upload_base", ""),
            resolution=config.get("resolution", ""),
            aspect_ratio=config.get("aspect_ratio", ""),
        )
    if kind == "hunyuan":
        return HunyuanBackend(
            script=config.get("script", HUNYUAN_SCRIPT),
            timeout=float(config.get("timeout", 300)),
        )
    if kind == "command":
        return CommandBackend(
            command=config.get("command", ""),
            timeout=float(config.get("timeout", 300)),
        )
    if kind == "mock":
        return MockBackend()
    raise ImageError("未知后端类型: %s" % kind, code="config")
