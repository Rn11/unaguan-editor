"""Startpunkt der Test-exe (siehe start.py)."""
import sys

import discowars

discowars.__version__ = "0.0.1"         # vor allen anderen Importen
from discowars import updates  # noqa: E402
from discowars.__main__ import main  # noqa: E402
from discowars.gui.main_window import MainWindow  # noqa: E402
from tests.paket import start  # noqa: E402

start.prepare(updates, updates, "discowars-v")
start.click_update(MainWindow)
sys.exit(main())
