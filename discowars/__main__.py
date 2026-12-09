"""Einstieg: ohne Argumente startet der Editor (GUI), mit Argumenten die Kommandozeile."""
import sys


def main() -> int:
    if sys.argv[1:2] == ["--selftest"]:
        from .selftest import run
        return run()
    if len(sys.argv) > 1 and sys.argv[1] not in ("--gui",) and not sys.argv[1].lower().endswith((".json", ".csv")):
        from .cli import main as cli_main
        return cli_main() or 0
    from .gui.app import main as gui_main
    return gui_main(sys.argv[2:] if sys.argv[1:2] == ["--gui"] else sys.argv[1:])


if __name__ == "__main__":
    sys.exit(main())
