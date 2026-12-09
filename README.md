# Unaguan Editor

Zwei Windows-Tools für zwei YouTube-Formate. Beide liegen im selben Repo, haben aber
eigene Ordner, eigene Tests und eigene Releases.

| Tool | Wofür | Download | Anleitung |
|---|---|---|---|
| **CS2 Clipper** | Kanal **DGA-tube** (CS:GO/CS2-Anfänger): schneidet Clips aus den Aufnahmen anhand deiner Timestamp-Notizen. | [Releases `v…`](https://github.com/Rn11/unaguan-editor/releases?q=CS2+Clipper&expanded=true) → `CS2Clipper-Setup-<Version>.exe` | [Wiki: Bedienungsanleitung](https://github.com/Rn11/unaguan-editor/wiki/Bedienungsanleitung) |
| **DiscoWars Overlay-Editor** | Serie **Discounter Wars** (Produktvergleich im Blindtest): erzeugt die Punktetabellen- und „Jetzt im Test“-Einblendungen als PNG-Paket plus VEGAS-Skript. | [Releases `discowars-v…`](https://github.com/Rn11/unaguan-editor/releases?q=DiscoWars&expanded=true) → `DiscoWars-Setup-<Version>.exe` | [Wiki: DiscoWars Overlay-Editor](https://github.com/Rn11/unaguan-editor/wiki/DiscoWars-Overlay-Editor) |

Beide Setups installieren nach `C:\Program Files` (Windows fragt nach Adminrechten) und
bringen ffmpeg mit. Neben dem Setup liegt jeweils ein ZIP zum Entpacken ohne Installation
und eine `SHA256SUMS.txt`. Alle Versionen `0.x` sind als *Pre-release* markiert.

## CS2 Clipper

Du schreibst dir beim Spielen oder Anschauen Zeiten in eine Notizdatei, die App ordnet sie
den Aufnahmen zu, zeigt alles auf einer Zeitleiste zum Feinjustieren und schneidet die
Clips heraus (auch als VEGAS-EDL und als Discord-Version unter 20 MB).

- Code: [`cs2clipper/`](cs2clipper/) (Kern-API: [`cs2clipper/core/README.md`](cs2clipper/core/README.md))
- Änderungen: [`CHANGELOG.md`](CHANGELOG.md)
- Die App prüft beim Start auf Updates und kann sich mit einem Klick aktualisieren.

## DiscoWars Overlay-Editor

Pro Folge entsteht eine Ereignisliste (`.punkte.json`): wer welchem Produkt wann wie viele
Punkte gibt. Die erfasst du per Tastatur beim Abspielen, über Vorschläge aus dem Transkript
oder lässt sie dir von einer KI im Chat vorschlagen. Der Renderer macht daraus die
Einblendungen im gewählten Stil (Standard: Kreidetafel).

- Code: [`discowars/`](discowars/) (Modul-Überblick: [`discowars/README.md`](discowars/README.md))
- Kurzanleitung: [`docs/discowars/ANLEITUNG.md`](docs/discowars/ANLEITUNG.md), Konzept: [`docs/discowars/KONZEPT.md`](docs/discowars/KONZEPT.md)
- Änderungen: [`discowars/CHANGELOG.md`](discowars/CHANGELOG.md)

## Aufbau des Repos

| Pfad | Inhalt |
|---|---|
| `cs2clipper/` | CS2 Clipper (Kern `core/`, Oberfläche `gui/`) |
| `discowars/` | DiscoWars Overlay-Editor (Renderer, Transkript, Oberfläche `gui/`) |
| `tests/core`, `tests/gui` | Tests CS2 Clipper |
| `tests/discowars` | Tests DiscoWars |
| `docs/discowars/` | Anleitung und Konzept DiscoWars |
| `docs/wiki/` | Quelle des [GitHub-Wikis](https://github.com/Rn11/unaguan-editor/wiki), wird bei Änderungen automatisch übertragen |
| `packaging/` | PyInstaller- und Inno-Setup-Dateien beider Tools |
| `scripts/` | Hilfsskripte für CI (ffmpeg holen, Release-Notizen, Discord) |

Wie man lokal testet und wie Releases entstehen: [`CONTRIBUTING.md`](CONTRIBUTING.md).
