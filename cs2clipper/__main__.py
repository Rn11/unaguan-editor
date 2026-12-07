"""Einstieg: ``python -m cs2clipper`` bzw. die gepackte .exe."""
import sys

if "--selftest" in sys.argv[1:]:
    from cs2clipper.selftest import selftest

    sys.exit(selftest())

from cs2clipper.gui.app import main  # noqa: E402

sys.exit(main())
