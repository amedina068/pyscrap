"""Pages for the guard and deadline tests. Browsers resolve *.localhost to 127.0.0.1 without DNS.

A page reaches the listener (127.0.0.1 and ::1, one port) at LISTENER_HOST or at its `h` param.
"""

import contextlib
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from fixtures.target import CHALLENGE

PAGE_HOST = "page.localhost"
LISTENER_HOST = "listener.localhost"

WORKER = 'new Worker(URL.createObjectURL(new Blob([`new WebSocket("ws://LISTENER/")`])))'
SW = 'navigator.serviceWorker.register("/sw.js")'
RTC = 'p = new RTCPeerConnection({iceServers: [{urls: "stun:LISTENER"}]}); p.createDataChannel("x"); p.createOffer().then(o => p.setLocalDescription(o))'
SW_PROTO = 'ServiceWorkerContainer.prototype.register.call(navigator.serviceWorker, "/sw.js")'
PAGES = {
    "/ws": ("text/html", '<title>ws</title><script>new WebSocket("ws://LISTENER/")</script>'),
    "/sw": ("text/html", f"<title>sw</title><script>{SW}</script>"),
    "/sw.js": ("text/javascript", 'fetch("http://LISTENER/", {mode: "no-cors"});'),
    "/worker": ("text/html", f"<title>worker</title><script>{WORKER}</script>"),
    "/rtc": ("text/html", f"<title>rtc</title><script>{RTC}</script>"),
    "/swproto": ("text/html", f"<title>swproto</title><script>{SW_PROTO}</script>"),
}


class PageServer:
    """Serves PAGES, and /challenge after `s` seconds. `hits` counts the listener connections."""

    def __init__(self) -> None:
        self.hits = 0
        self._listeners = [socket.create_server(("127.0.0.1", 0))]
        port = self._listeners[0].getsockname()[1]
        self._listeners.append(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
        self._listeners[-1].bind(("127.0.0.1", port))
        self._listeners.append(socket.create_server(("::1", port), family=socket.AF_INET6))

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                parts = urlsplit(self.path)
                query = parse_qs(parts.query)
                code, ctype, data = 404, "text/plain", b""
                if parts.path == "/challenge":
                    time.sleep(float(query["s"][0]))
                    code, ctype, data = 403, "text/html", CHALLENGE
                elif parts.path in PAGES:
                    ctype, body = PAGES[parts.path]
                    host = query.get("h", [LISTENER_HOST])[0]
                    code, data = 200, body.replace("LISTENER", f"{host}:{port}").encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.end_headers()
                self.wfile.write(data)

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._httpd.daemon_threads = True
        self.url = f"http://{PAGE_HOST}:{self._httpd.server_address[1]}"
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()
        for listener in self._listeners:
            threading.Thread(target=self._accept, args=(listener,), daemon=True).start()

    def _accept(self, listener: socket.socket) -> None:
        while True:
            try:
                udp = listener.type == socket.SOCK_DGRAM
                listener.recv(2048) if udp else listener.accept()[0].close()
            except OSError:
                return
            self.hits += 1

    def stop(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        for listener in self._listeners:
            with contextlib.suppress(OSError):
                listener.shutdown(socket.SHUT_RDWR)
            listener.close()
