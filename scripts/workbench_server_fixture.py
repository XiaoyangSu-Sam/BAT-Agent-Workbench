"""Serve a disposable workbench on a loopback port until the browser check closes stdin."""
import os
from pathlib import Path
import socket
import sys
import threading

import uvicorn

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent_harness.server import create_app


if __name__ == "__main__":
    if "--demo" in sys.argv[2:]:
        os.environ["AGENT_HARNESS_MODEL_PROVIDER"] = "fake"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(create_app(sys.argv[1]), log_level="warning"))

        def stop_on_eof():
            sys.stdin.buffer.read()
            server.should_exit = True

        threading.Thread(target=stop_on_eof, daemon=True).start()
        sock.listen()
        print(sock.getsockname()[1], flush=True)
        server.run(sockets=[sock])
