"""Einstieg: ohne Argumente startet der Editor (GUI), mit Argumenten die Kommandozeile."""
import os
import sys


def main() -> int:
    if sys.argv[1:2] == ["--selftest"]:
        from .selftest import run
        return run()
    # Datei als erstes Argument (Doppelklick, „Öffnen mit“, Video/Transkript auf die exe gezogen) -> Editor
    if len(sys.argv) > 1 and sys.argv[1] != "--gui" and not sys.argv[1].lower().endswith((".json", ".csv")) \
            and not os.path.isfile(sys.argv[1]):
        from .cli import main as cli_main
        return cli_main() or 0
    from .gui.app import main as gui_main
    return gui_main(sys.argv[2:] if sys.argv[1:2] == ["--gui"] else sys.argv[1:])


if __name__ == "__main__":
    sys.exit(main())
