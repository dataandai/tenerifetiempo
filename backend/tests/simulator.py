"""A deterministic local HTTP source on a real socket. Never talks to the internet."""

import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

type Answer = Callable[[BaseHTTPRequestHandler], None]


def reply(
    status: int,
    body: bytes,
    *,
    declared: int | None = None,
    headers: dict[str, str] | None = None,
) -> Answer:
    """``declared`` larger than the body imitates a connection cut in the middle."""

    def answer(request: BaseHTTPRequestHandler) -> None:
        request.send_response(status)
        request.send_header("Content-Length", str(declared or len(body)))
        for name, value in (headers or {}).items():
            request.send_header(name, value)
        request.end_headers()
        request.wfile.write(body)

    return answer


def drip(body: bytes, pause: float) -> Answer:
    """Keeps sending, so that only a deadline for the whole attempt can stop it."""

    def answer(request: BaseHTTPRequestHandler) -> None:
        request.send_response(200)
        request.send_header("Content-Length", str(len(body)))
        request.end_headers()
        for n in range(len(body)):
            request.wfile.write(body[n : n + 1])
            time.sleep(pause)

    return answer


class Simulator:
    def __init__(self) -> None:
        self.answers: dict[str, Answer] = {}
        self.default: Answer = reply(404, b'{"error":[]}')
        self.requests: list[str] = []
        self.url = ""


@contextmanager
def simulator() -> Iterator[Simulator]:
    state = Simulator()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            state.requests.append(self.path)
            try:
                state.answers.get(self.path, state.default)(self)
            except ConnectionError:
                pass  # the client gave up, as intended

        def log_message(self, *_: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    state.url = f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()
