"""Start the service: ``python -m assistant_tools`` (see --help for options)."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

from .dataset import DataError
from .server import make_server
from .service import ToolService
from .state import State

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m assistant_tools", description="Serve the Alcovia assistant tools."
    )
    parser.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path(os.environ.get("DATA_DIR", PROJECT_ROOT / "data")),
        help="folder holding the dataset JSON files (default: ./data)",
    )
    parser.add_argument(
        "--actions-log",
        type=Path,
        default=Path(os.environ.get("ACTIONS_LOG", PROJECT_ROOT / "actions_log.jsonl")),
        help="JSON Lines file that every successful action is appended to",
    )
    options = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    log = logging.getLogger("assistant_tools")
    try:
        state = State(options.data_dir, options.actions_log)
    except DataError as error:
        log.error("cannot start: %s", error)
        return 1
    for issue in state.dataset.issues:
        log.info("data: %s", issue)
    if state.log.entries:
        log.info("replayed %d action(s) from %s", len(state.log.entries), options.actions_log)

    server = make_server(ToolService(state), options.host, options.port)
    host, port = server.server_address[:2]
    log.info("serving on http://%s:%s (now = %s)", host, port, state.dataset.now.isoformat())
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log.info("stopping")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
