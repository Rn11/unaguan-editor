"""Startpunkt der exe (PyInstaller braucht ein Skript, kein ``-m``)."""
import sys

from discowars.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
