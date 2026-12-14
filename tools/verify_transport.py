#!/usr/bin/env python3
"""Network-layer verification for the standalone app.

Runs a local HTTP server that mimics the ways a real image CDN misbehaves
and checks that the transport / backend survive each of them:

  1. plain image download                 -> works
  2. 302 redirect to another host         -> followed
  3. HTML error page instead of an image  -> reported, not saved
  4. HTTP 403 on the image                -> reported with the status
  5. JSON API reply                       -> parsed correctly
  6. a transport that always dies         -> the next stack takes over
  7. b64_json reply                       -> used without any CDN download
  8. url reply                            -> downloaded as fallback
  9. async 202 + task polling             -> resolved to image bytes
 10. public upload -> edits image_url     -> Key-less upload, JSON edits

Run:  python tools/verify_transport.py
"""
import base64
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, APP)

from oneclick_pillow import transport  # noqa: E402
from oneclick_pillow.backends import ImageError, OpenAICompatBackend  # noqa: E402

PASS, FAIL = [], []

PNG = (b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
# A bigger payload so it clears the backend's "image data incomplete" check.
BIG_PNG = (b"\x89PNG\r\n\x1a\n" + b"\x00" * 1024)
BIG_B64 = base64.b64encode(BIG_PNG).decode("ascii")

# What the fake API server actually received.
RECEIVED = {}

# Task-state machine for the async test.
TASK_POLLS = {"n": 0}


def step(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print("%s %-40s %s" % ("PASS" if ok else "FAIL", name, detail))
    return ok


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _send(self, code, body, ctype="application/octet-stream", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/image.png":
            self._send(200, PNG, "image/png")
        elif path == "/bigimage.png":
            self._send(200, BIG_PNG, "image/png")
        elif path == "/redirect":
            self._send(302, b"", "text/plain",
                       {"Location": "/image.png"})
        elif path == "/notimage":
            self._send(200, b"<html><body>error</body></html>", "text/html")
        elif path == "/forbidden":
            self._send(403, b"denied", "text/plain")
        elif path == "/api":
            body = json.dumps({"data": [{"url": "http://127.0.0.1/image.png"}]}).encode()
            self._send(200, body, "application/json")
        elif "/images/tasks/" in path:
            # Async task: "running" once, then "completed" with bytes.
            TASK_POLLS["n"] += 1
            TASK_POLLS["url"] = self.path
            if TASK_POLLS["n"] < 2:
                body = json.dumps({"status": "running", "stage": "generating"}).encode()
            else:
                body = json.dumps({"status": "completed",
                                   "data": [{"b64_json": BIG_B64}]}).encode()
            self._send(200, body, "application/json")
        elif path == "/broken":
            # Close the connection without a response -> transport error.
            self.close_connection = True
            try:
                self.connection.close()
            except Exception:
                pass
        else:
            self._send(404, b"nope", "text/plain")

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length)
        path = self.path.split("?", 1)[0]

        # Public, Key-less reference upload (separate host in real life).
        if path.endswith("/images/uploads"):
            RECEIVED["upload"] = {
                "auth": self.headers.get("Authorization") or "",
                "content_type": self.headers.get("Content-Type") or "",
                "has_png": BIG_PNG in raw,
            }
            host = self.headers.get("Host") or "127.0.0.1"
            resp = {"id": "asset-1", "state": "ready",
                    "url": "http://%s/uploaded.png" % host}
            self._send(200, json.dumps(resp).encode(), "application/json")
            return

        prompt = ""
        try:
            parsed = json.loads(raw.decode("utf-8"))
            prompt = str(parsed.get("prompt") or "")
            RECEIVED["response_format"] = parsed.get("response_format") or ""
            RECEIVED["images"] = parsed.get("images") or []
        except Exception:
            pass

        if path.endswith("/images/edits"):
            RECEIVED["edits"] = {
                "content_type": self.headers.get("Content-Type") or "",
                "length": len(raw),
                "has_png": BIG_PNG in raw,
                "has_prompt": b"a cat on a pillow" in raw,
                "auth": self.headers.get("Authorization") or "",
                "idempotency": self.headers.get("Idempotency-Key") or "",
            }

        # Async: return a task handle, no image yet.
        if "ASYNC_TASK" in prompt:
            TASK_POLLS["n"] = 0
            host = self.headers.get("Host") or "127.0.0.1"
            resp = {"request_id": "req-async-1", "status": "queued",
                    "status_url": "http://%s/v1/images/tasks/req-async-1" % host}
            self._send(202, json.dumps(resp).encode(), "application/json")
            return

        # URL mode: force the download fallback.
        if "URL_MODE" in prompt:
            host = self.headers.get("Host") or "127.0.0.1"
            resp = {"data": [{"url": "http://%s/bigimage.png" % host}]}
            self._send(200, json.dumps(resp).encode(), "application/json")
            return

        resp = {"data": [{"b64_json": BIG_B64}]}
        self._send(200, json.dumps(resp).encode(), "application/json")


def main():
    print("=" * 74)
    print("一键出图 独立应用 · 网络层验证")
    print("=" * 74)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    base = "http://127.0.0.1:%d" % port
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    try:
        t = transport.Transport(timeout=10, use_env_proxy=False)

        # 1) plain download
        response = t.send("GET", base + "/image.png", headers={"Accept": transport.IMAGE_ACCEPT})
        ok = response.status == 200 and transport.looks_like_image(response.body)
        step("下载普通图片", ok, "HTTP %s / %d 字节" % (response.status, len(response.body)))

        # 2) redirect is followed
        response = t.send("GET", base + "/redirect", headers={"Accept": transport.IMAGE_ACCEPT})
        ok = response.status == 200 and transport.looks_like_image(response.body)
        step("跟随 302 重定向", ok, "HTTP %s" % response.status)

        # 3) a non-image body is detected
        response = t.send("GET", base + "/notimage")
        ok = response.status == 200 and not transport.looks_like_image(response.body)
        step("识别非图片响应", ok, "content-type=%s" % response.content_type)

        # 4) an HTTP error is surfaced with its status
        response = t.send("GET", base + "/forbidden")
        step("透传 HTTP 错误码", response.status == 403, "HTTP %s" % response.status)

        # 5) JSON API reply
        response = t.send("GET", base + "/api")
        payload = response.json()
        ok = payload["data"][0]["url"].endswith("/image.png")
        step("解析 JSON 响应", ok, str(payload["data"][0]["url"]))

        # 6) every stack dies -> a clear TransportError
        try:
            response = t.send("GET", base + "/broken")
            ok = False
            detail = "未抛异常"
        except transport.TransportError as exc:
            ok = "urllib" in str(exc)
            detail = str(exc)[:70]
        step("全栈失败时抛出明确错误", ok, detail)

        # 6b) the fallback really works: break urllib only
        class BrokenUrllib(transport.Transport):
            def _urllib_send(self, *args, **kwargs):
                raise RuntimeError("模拟 urllib 不可用")

        fallback = BrokenUrllib(timeout=10, use_env_proxy=False)
        response = fallback.send("GET", base + "/image.png",
                                 headers={"Accept": transport.IMAGE_ACCEPT})
        ok = response.status == 200 and transport.looks_like_image(response.body)
        step("urllib 失效后由其他栈接管", ok, "HTTP %s" % response.status)

        # 7) the backend refuses to save a non-image payload
        backend = OpenAICompatBackend(base=base, api_key="k", timeout=20)
        try:
            backend._download(base + "/notimage", __import__("time").monotonic() + 20)
            ok = False
            detail = "未抛异常"
        except ImageError as exc:
            ok = "不是图片" in str(exc)
            detail = str(exc)[:70]
        step("后端拒绝非图片内容", ok, detail)

        # 8) the backend surfaces an HTTP error during download
        try:
            backend._download(base + "/forbidden", __import__("time").monotonic() + 20)
            ok = False
            detail = "未抛异常"
        except ImageError as exc:
            ok = "403" in str(exc)
            detail = str(exc)[:70]
        step("后端透传下载错误码", ok, detail)

        # 9) the backend downloads a real image
        raw = backend._download(base + "/image.png", __import__("time").monotonic() + 20)
        step("后端下载正常图片", transport.looks_like_image(raw),
             "%d 字节" % len(raw))

        # 10) the full generate() path over the local API
        raw = backend.generate("a cat on a pillow")
        ok = raw == BIG_PNG
        step("generate() 走通 API", ok, "%d 字节" % len(raw))

        # 11) multipart upload (stage 2: reference image) survives intact
        raw = backend.generate("a cat on a pillow", ref_bytes=BIG_PNG)
        got = RECEIVED.get("edits") or {}
        ok = (raw == BIG_PNG
              and got.get("has_png")
              and got.get("has_prompt")
              and got.get("content_type", "").startswith("multipart/form-data;")
              and got.get("auth", "").startswith("Bearer ")
              and bool(got.get("idempotency")))
        step("multipart 上传完整送达", ok,
             "字段 %s / 图片 %s / 鉴权 %s"
             % (got.get("has_prompt"), got.get("has_png"), bool(got.get("auth"))))

        # 12) b64_json is requested by default (no CDN hop needed)
        backend2 = OpenAICompatBackend(base=base, api_key="k", timeout=20)
        raw = backend2.generate("a cat on a pillow")
        ok = (raw == BIG_PNG and RECEIVED.get("response_format") == "b64_json")
        step("默认请求 b64_json 并直接解码", ok,
             "response_format=%s" % RECEIVED.get("response_format"))

        # 13) url reply falls back to a CDN download
        raw = backend2.generate("URL_MODE a cat")
        step("url 回复自动回退下载", raw == BIG_PNG, "%d 字节" % len(raw))

        # 14) async 202 + status_url polling resolves to image bytes
        raw = backend2.generate("ASYNC_TASK a cat")
        ok = (raw == BIG_PNG and TASK_POLLS.get("n", 0) >= 2
              and "/images/tasks/" in TASK_POLLS.get("url", ""))
        step("异步任务轮询拿到图片", ok,
             "轮询 %d 次" % TASK_POLLS.get("n", 0))

        # 15) public upload: bytes to the Key-less host, URL into JSON edits
        backend3 = OpenAICompatBackend(base=base, api_key="k", timeout=20,
                                       upload_base=base)
        raw = backend3.generate("a cat on a pillow", ref_bytes=BIG_PNG)
        up = RECEIVED.get("upload") or {}
        edits = RECEIVED.get("edits") or {}
        images = RECEIVED.get("images") or []
        ok = (raw == BIG_PNG
              and up.get("has_png")
              and not up.get("auth")
              and edits.get("content_type", "").startswith("application/json")
              and any("uploaded.png" in str(img.get("image_url"))
                      for img in images if isinstance(img, dict)))
        step("公开上传→edits 用 image_url", ok,
             "上传鉴权=%s edits=%s" % ("无" if not up.get("auth") else "有",
                                      edits.get("content_type")))
    finally:
        srv.shutdown()

    print("=" * 74)
    print("通过 %d / %d" % (len(PASS), len(PASS) + len(FAIL)))
    if FAIL:
        print("失败: %s" % ", ".join(FAIL))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
