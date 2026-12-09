# CS2 Clipper

Windows-App zum Ausschneiden von CS2-Clips anhand von Timestamp-Notizen.

> **Schwester-Tool:** [DiscoWars Overlay-Editor](docs/discowars/KONZEPT.md) (Ordner `discowars/`) erzeugt die Punktetabellen-Einblendungen für DiscoWars. Eigene Releases mit Tag `discowars-v…`, [Kurzanleitung](docs/discowars/ANLEITUNG.md).

## Releases

Releases laufen automatisch: Wird auf `main` eine neue Version in `pyproject.toml`
eingetragen (z. B. `0.0.3`), baut CI die Windows-App, legt Tag `v0.0.3` und das
GitHub-Release mit `CS2Clipper-Setup-0.0.3.exe` und ZIP an und meldet es per
Discord (Secret `DISCORD_WEBHOOK_URL`). Versionen `0.x` erscheinen als Pre-release.

Release-Notizen kommen aus [`CHANGELOG.md`](CHANGELOG.md): Beim Versions-Bump dort einen
Abschnitt `## <Version>` ergänzen. Änderungen an alten Abschnitten werden beim nächsten
Push auf `main` auch in die bestehenden Releases übernommen.
