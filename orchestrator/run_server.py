from __future__ import annotations

import argparse
import sys
import webbrowser
from pathlib import Path

ORCH_ROOT = Path(__file__).resolve().parent
if str(ORCH_ROOT) not in sys.path:
    sys.path.insert(0, str(ORCH_ROOT))

import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(description="TrendFlow Sourcing Studio Server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    url = f"http://{args.host}:{args.port}"
    print(f"\n=== TrendFlow Sourcing Studio ===")
    print(f"Dashboard URL : {url}")
    print(f"Press Ctrl+C to stop.\n")

    if not args.no_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass

    uvicorn.run("api.server:app", host=args.host, port=args.port, reload=False)


if __name__ == "__main__":
    main()
