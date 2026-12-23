"""Nur für den Pakettest: macht aus der echten App eine „alte“ Version 0.0.1.

Sie findet ihr Update in einem lokalen Ordner (``PAKETTEST_DIR``) statt auf GitHub und klickt
selbst auf „Jetzt aktualisieren“. Alles danach (Prüfsumme, Auspacken, Hilfsskript, Beenden, Setup,
Neustart) läuft genau wie beim Nutzer. Wird nie ausgeliefert, siehe ``ENTRY`` in den spec-Dateien.
"""
import hashlib
import io
import os
from pathlib import Path


class Response(io.BytesIO):
    headers: dict       # eigene Klasse, weil BytesIO keine Attribute annimmt


def prepare(updates, selfupdate, tag_prefix):
    folder = Path(os.environ["PAKETTEST_DIR"])
    files = [p for p in folder.iterdir() if p.suffix in (".exe", ".zip")]
    assets = [{"name": p.name, "browser_download_url": "https://github.com/x/" + p.name, "size": p.stat().st_size,
               "digest": "sha256:" + hashlib.sha256(p.read_bytes()).hexdigest()} for p in files]
    release = {"tag_name": tag_prefix + os.environ["PAKETTEST_VERSION"], "assets": assets}

    def _open(url, timeout, start=0):
        f = Response((folder / url.rsplit("/", 1)[1]).read_bytes())
        f.headers = {"Content-Length": str(len(f.getvalue()))}
        return f
    updates.fetch_releases = lambda timeout=0: [release]
    selfupdate._open = _open


def click_update(window_class):
    from PySide6.QtCore import QTimer
    original = window_class._update_result

    def _update_result(self, info, manual, error):
        original(self, info, manual, error)
        if "#install" in self.update_label.text():
            QTimer.singleShot(500, lambda: self._update_link("#install"))
    window_class._update_result = _update_result
