"""Einstieg: ``python -m cs2clipper`` bzw. die gepackte .exe."""
from __future__ import annotations

import sys


def main() -> int:
    if "--selftest" in sys.argv[1:]:
        from cs2clipper.selftest import selftest

        return selftest()
    from cs2clipper.gui.app import main as gui_main

    return gui_main() or 0


if __name__ == "__main__":
    sys.exit(main())
