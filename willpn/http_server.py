import collections
import http.server
import json
import logging
import math
import re
import socket
import socketserver
import ssl
import struct
import threading
import time
import traceback
from urllib.parse import parse_qs, urlsplit

from .util import Error, log

MAX_BODY = 2 * 1024 * 1024
MAX_BIG_BODY = 32 * 1024 * 1024
MAX_CONNECTIONS = 256
MAX_PER_IP = 16
MAX_TOKEN = 200
HANDSHAKE_TIMEOUT = 5
READ_TIMEOUT = 10
REQUEST_DEADLINE = 20
RANK = {"read": 1, "full": 2, "owner": 3}
CIPHERS = "ECDHE+AESGCM:ECDHE+CHACHA20"
HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
    "Connection": "close",
}

access = logging.getLogger("willpn.access")


class Response:
    def __init__(self, body=b"", status=200, content_type="application/json", headers=None, after=None):
        self.body = body if isinstance(body, bytes) else body.encode()
        self.status = status
        self.content_type = content_type
        self.headers = headers or {}
        self.after = after


def to_json(value, status=200):
    body = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return Response(body, status, "application/json; charset=utf-8")


def redact(path):
    return re.sub(r"^/sub/[^/?#]+", "/sub/***", path or "")[:300]


def _short(text):
    if len(text) > 40:
        raise ValueError("number is too long")
    return text


def _float(text):
    value = float(_short(text))
    if not math.isfinite(value):
        raise ValueError("number is out of range")
    return value


def _reject(_):
    raise ValueError("NaN is not JSON")


def parse_json(raw):
    return json.loads(raw.decode("utf-8"), parse_constant=_reject,
                      parse_int=lambda text: int(_short(text)), parse_float=_float)


def make_context(cert, key):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.set_ciphers(CIPHERS)
    context.options |= ssl.OP_NO_COMPRESSION | ssl.OP_CIPHER_SERVER_PREFERENCE | ssl.OP_SINGLE_ECDH_USE
    context.options |= getattr(ssl, "OP_NO_RENEGOTIATION", 0)
    context.load_cert_chain(str(cert), str(key))
    return context


class Request:
    def __init__(self, app, params, query, ip=None):
        self.app = app
        self.params = params
        self.query = query
        self.ip = ip
        self.body = {}

    def int_query(self, name, default, low=0, high=100000):
        value = self.query.get(name, str(default))
        if not re.fullmatch(r"[0-9]{1,15}", value) or not low <= int(value) <= high:
            raise Error("{}: expected an integer {}..{}".format(name, low, high), 422)
        return int(value)


class Handler(http.server.BaseHTTPRequestHandler):
    dispatched = False

    def version_string(self):
        return "nginx"

    def log_message(self, *args):
        pass

    def send_error(self, code, message=None, explain=None):
        if not self.dispatched:
            self.server.guard.fail(self.client_address[0], "malformed request", 0.5)
        super().send_error(code, message, explain)

    def handle_one_request(self):
        self.started = time.monotonic()
        self.deadline = threading.Timer(REQUEST_DEADLINE, self._abort)
        self.deadline.daemon = True
        self.deadline.start()
        try:
            super().handle_one_request()
        finally:
            self.deadline.cancel()

    def _abort(self):
        try:
            socket.socket.shutdown(self.connection, socket.SHUT_RDWR)
        except OSError:
            pass

    def _read_body(self, route):
        if self.headers.get("Transfer-Encoding"):
            raise Error("chunked bodies are not supported", 411)
        length = self.headers.get("Content-Length") or "0"
        limit = MAX_BIG_BODY if route.big_body else MAX_BODY
        if not re.fullmatch(r"[0-9]{1,10}", length) or int(length) > limit:
            raise Error("request body is too large or invalid", 413)
        raw = self.rfile.read(int(length))
        if len(raw) != int(length):
            raise Error("incomplete request body")
        self.deadline.cancel()
        if not raw:
            return {}
        try:
            return parse_json(raw)
        except (ValueError, RecursionError) as e:
            raise Error("invalid JSON") from e

    def respond(self):
        ip = self.client_address[0]
        guard = self.server.guard
        try:
            url = urlsplit(self.path)
            query = {k: v[-1] for k, v in parse_qs(url.query, max_num_fields=50).items()}
        except ValueError as e:
            raise Error("invalid URL") from e
        app, router = self.server.app, self.server.router
        route, params, other_method = router.match(self.command, url.path)
        request = Request(app, params, query, ip)

        if route and route.scope == "public":
            try:
                return router.call(route, request)
            except Error as e:
                if e.status == 404:
                    guard.fail(ip, "unknown subscription")
                raise
        if not url.path.startswith("/api/"):
            guard.fail(ip, "unknown path " + redact(url.path)[:60])
            raise Error("not found", 404)
        if not app.api_allowed(ip):
            guard.fail(ip, "api access from a foreign address")
            raise Error("not found", 404)

        scheme, _, token = self.headers.get("Authorization", "").partition(" ")
        token = token.strip()
        scope = None
        if scheme.lower() == "bearer" and len(token) <= MAX_TOKEN:
            scope = app.authenticate(token)
        if not scope:
            guard.fail(ip, "bad token")
            raise Error("unauthorized", 401)
        if not route:
            if other_method:
                raise Error("method not allowed", 405)
            raise Error("not found", 404)
        if RANK.get(scope, 0) < RANK[route.scope]:
            raise Error("this token has no access to that operation", 403)

        if self.command == "GET":
            self.deadline.cancel()
        else:
            request.body = self._read_body(route)
        return router.call(route, request)

    def dispatch(self):
        self.dispatched = True
        try:
            response = self.respond()
        except Error as e:
            response = to_json({"error": str(e)}, e.status)
        except Exception:
            log(traceback.format_exc(), logging.ERROR)
            response = to_json({"error": "internal error"}, 500)
        try:
            self.send_response(response.status)
            headers = dict(HEADERS, **{"Content-Type": response.content_type,
                                       "Content-Length": str(len(response.body))})
            headers.update(response.headers)
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(response.body)
        except OSError:
            pass
        access.info("%s %s %s %d %d %dms", self.client_address[0], self.command, redact(self.path),
                    response.status, len(response.body), (time.monotonic() - self.started) * 1000)
        if response.after:
            threading.Timer(0.5, response.after).start()

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = dispatch


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 1024

    def __init__(self, address, app, router):
        self.app = app
        self.router = router
        self.guard = app.guard
        self.slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        self.per_ip = collections.Counter()
        self.per_ip_lock = threading.Lock()
        self.context = make_context(app.certs.cert, app.certs.key)
        app.certs.server_context = self.context
        super().__init__(address, Handler)

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = "willpn", self.server_address[1]

    @staticmethod
    def _drop(sock):
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        except OSError:
            pass
        sock.close()

    def process_request(self, request, client_address):
        ip = client_address[0]
        if not self.guard.allow(ip) or not self.slots.acquire(False):
            self._drop(request)
            return
        with self.per_ip_lock:
            self.per_ip[ip] += 1
            allowed = self.guard.trusted(ip) or self.per_ip[ip] <= MAX_PER_IP
        if allowed:
            try:
                super().process_request(request, client_address)
                return
            except Exception as e:
                log("connection: {}".format(e), logging.ERROR)
        else:
            self.guard.fail(ip, "too many parallel connections", 0.1)
        self._drop(request)
        self._release(ip)

    def _release(self, ip):
        with self.per_ip_lock:
            self.per_ip[ip] -= 1
            if self.per_ip[ip] <= 0:
                del self.per_ip[ip]
        self.slots.release()

    def process_request_thread(self, request, client_address):
        ip = client_address[0]
        conn = request
        try:
            request.settimeout(HANDSHAKE_TIMEOUT)
            try:
                conn = self.context.wrap_socket(request, server_side=True)
            except OSError:
                self.guard.fail(ip, "failed TLS handshake", 0.5)
                return
            conn.settimeout(READ_TIMEOUT)
            self.finish_request(conn, client_address)
        except OSError:
            pass
        except Exception as e:
            log("request: {}".format(e), logging.ERROR)
        finally:
            self.shutdown_request(conn)
            self._release(ip)
