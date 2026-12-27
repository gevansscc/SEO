import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ.update(ADMIN_PASSWORD="test-password", DISABLE_JOBS="1", DATA_DIR="/nonexistent", no_proxy="127.0.0.1,localhost")

import pytest

from app import db


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    db.init()
    return tmp_path


@pytest.fixture
def serve():
    """serve(fn) starts a server. fn(path, headers) returns (status, headers, body) or (…, cut) to drop the connection after `cut` bytes."""
    servers = []

    def start(fn):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                status, headers, body, *cut = fn(self.path, self.headers)
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command == "GET":
                    self.wfile.write(body[:cut[0]] if cut else body)
                self.close_connection = True
            do_HEAD = do_GET

            def log_message(self, *a):
                pass
        s = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        servers.append(s)
        return f"http://127.0.0.1:{s.server_port}"
    yield start
    for s in servers:
        s.shutdown()
