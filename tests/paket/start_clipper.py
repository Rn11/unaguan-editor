"""Startpunkt der Test-exe (siehe start.py)."""
import sys

import cs2clipper

cs2clipper.__version__ = "0.0.1"        # vor allen anderen Importen
from cs2clipper.__main__ import main  # noqa: E402
from cs2clipper.core import selfupdate, updates  # noqa: E402
from cs2clipper.gui.main_window import MainWindow  # noqa: E402
from tests.paket import start  # noqa: E402

start.prepare(updates, selfupdate, "v")
start.click_update(MainWindow)
sys.exit(main())
