"""Start der App in einem eigenen Prozess."""
import os
import subprocess
import sys

CLOSE_WHILE_LOADING = """
import sys
from cs2clipper.gui import app
from cs2clipper.gui.main_window import MainWindow

show = MainWindow.show_and_restore
MainWindow.show_and_restore = lambda win: (show(win), win.close())
sys.exit(app.main(["cs2clipper"]))
"""


def test_closing_while_loading_ends_the_app(tmp_path):
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "CS2CLIPPER_STATE_DIR": str(tmp_path),
           "CS2CLIPPER_NO_UPDATE_CHECK": "1"}
    assert subprocess.run([sys.executable, "-c", CLOSE_WHILE_LOADING], env=env, timeout=60).returncode == 0
