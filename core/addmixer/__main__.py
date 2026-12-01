"""Start the core:  python -m addmixer [--port N]

Prints one line `ADDMIXER_READY {"port": N}` when it accepts connections.
With --exit-on-stdin-close the core stops when its parent (Electron) goes away.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import threading

import uvicorn

from .api import create_app
from .runner import free_port


def main() -> None:
    ap = argparse.ArgumentParser(prog="addmixer")
    ap.add_argument("--port", type=int, default=0, help="0 = pick a free port")
    ap.add_argument("--exit-on-stdin-close", action="store_true")
    args = ap.parse_args()
    port = args.port or free_port()

    def ready() -> None:
        print("ADDMIXER_READY " + json.dumps({"port": port}), flush=True)

    if args.exit_on_stdin_close:
        def watch() -> None:
            try:
                sys.stdin.buffer.read()
            finally:
                os.kill(os.getpid(), signal.SIGTERM if sys.platform != "win32" else signal.SIGINT)
        threading.Thread(target=watch, daemon=True).start()

    # Local only: the core is never exposed to the network.
    uvicorn.run(create_app(on_ready=ready), host="127.0.0.1", port=port, log_level="warning",
                timeout_graceful_shutdown=3)


if __name__ == "__main__":
    main()
