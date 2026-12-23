# Mitarbeiten

Das Repo enthält zwei unabhängige Tools: **CS2 Clipper** (`cs2clipper/`) und den
**DiscoWars Overlay-Editor** (`discowars/`). Eine Änderung betrifft normalerweise nur eins
davon; bitte Code, Tests, Changelog und Version des jeweils anderen Tools nicht anfassen.

## Lokal einrichten

Python 3.11 oder neuer. ffmpeg muss für die Tests im `PATH` liegen (oder
`python scripts/fetch_ffmpeg.py ffmpeg` holt es unter Windows).

```bash
# CS2 Clipper
pip install -e ".[dev]"
python -m cs2clipper            # App starten
pytest tests/core tests/gui     # Tests

# DiscoWars Overlay-Editor
pip install -r packaging/discowars-requirements.txt pytest pytest-qt
python -m discowars             # App starten (python -m discowars --help für die Kommandozeile)
pytest tests/discowars          # Tests
```

Unter Linux brauchen die Oberflächen-Tests zusätzlich
`libegl1 libgl1 libxkbcommon0 libfontconfig1 libdbus-1-3`.

## CI

| Workflow | Prüft |
|---|---|
| `core-tests.yml` | Kern des CS2 Clippers (Ubuntu + Windows, echtes ffmpeg) |
| `gui-tests.yml` | Oberfläche des CS2 Clippers |
| `ci.yml` | Windows-Build, Selbsttest und Release des CS2 Clippers |
| `discowars.yml` | Tests, Build, Selbsttest und Release des DiscoWars-Editors |
| Job `pakettest` in `ci.yml` und `discowars.yml` | Echte ZIP und echtes Setup: Start, Update aus der App, Abbruch, Installation über alte Versionen (`tests/paket/`). Releases warten darauf. |
| `wiki-sync.yml` | Überträgt `docs/wiki/` ins GitHub-Wiki |

## Releases

Releases entstehen automatisch, sobald eine neue Version auf `main` landet. Bitte nur nach
größeren Arbeitspaketen und höchstens zwei Releases in sechs Stunden.

| | CS2 Clipper | DiscoWars Overlay-Editor |
|---|---|---|
| Version erhöhen in | `pyproject.toml` und `cs2clipper/__init__.py` | `discowars/__init__.py` |
| Release-Notizen | Abschnitt `## <Version>` in `CHANGELOG.md` | Abschnitt `## <Version>` in `discowars/CHANGELOG.md` |
| Tag | `v<Version>` | `discowars-v<Version>` |
| Dateien | `CS2Clipper-Setup-<Version>.exe`, ZIP, `SHA256SUMS.txt` | `DiscoWars-Setup-<Version>.exe`, ZIP, `SHA256SUMS.txt` |

Changelog-Punkte auf Deutsch und für Nutzer schreiben: Der erste Satz sagt, was neu ist und
wie man es benutzt, denn daraus wird auch die Discord-Ankündigung gebaut.
Die Update-Prüfung des CS2 Clippers ignoriert `discowars-v…`-Tags, die beiden Tools kommen
sich also nicht in die Quere.
