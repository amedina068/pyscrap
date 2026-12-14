"""Pages that open a WebSocket or a service worker to a private listener.

The page server and the listener run on 127.0.0.1. The browsers resolve each
*.localhost name to 127.0.0.1 without DNS. The tests tell the guard that the
page host is public and that the listener host is 127.0.0.1.
"""

import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PAGE_HOST = "page.localhost"
LISTENER_HOST = "listener.localhost"

PAGES = {
    "/ws": ("text/html", '<title>ws</title><script>new WebSocket("ws://LISTENER/")</script>'),
    "/sw": (
        "text/html",
        '<title>sw</title><script>navigator.serviceWorker.register("/sw.js")</script>',
    ),
    "/sw.js": ("text/javascript", 'fetch("http://LISTENER/", {mode: "no-cors"});'),
}


class PageServer:
    """Serves PAGES. `hits` counts the TCP connections to the listener."""

    def __init__(self) -> None:
        self.hits = 0
        self._listener = socket.create_server(("127.0.0.1", 0))
        listener = f"{LISTENER_HOST}:{self._listener.getsockname()[1]}"

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                ctype, body = PAGES.get(self.path, ("text/plain", ""))
                data = body.replace("LISTENER", listener).encode()
                self.send_response(200 if body else 404)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args) -> None:
                pass

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._httpd.daemon_threads = True
        self.url = f"http://{PAGE_HOST}:{self._httpd.server_address[1]}"
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                conn, _ = self._listener.accept()
            except OSError:
                return
            self.hits += 1
            conn.close()

    def stop(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._listener.shutdown(socket.SHUT_RDWR)
        self._listener.close()
