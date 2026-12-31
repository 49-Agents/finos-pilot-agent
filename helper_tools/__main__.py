"""Starts the helper tools as a service: HELPER_TOOLS=1 python -m helper_tools"""

from __future__ import annotations

import os
import sys


def main() -> int:
    if os.environ.get("HELPER_TOOLS", "").strip() != "1":
        print("The helper tools are switched off. Set HELPER_TOOLS=1 to start them.")
        return 0

    import uvicorn  # here, so that being switched off costs nothing

    from helper_tools.server import PORT, make_app

    uvicorn.run(make_app(), host="0.0.0.0", port=PORT, log_level="info")
    return 0


if __name__ == "__main__":
    sys.exit(main())
