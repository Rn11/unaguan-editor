"""Beispieldaten für die Aussehen-Vorschau (WYSIWYG beim Bearbeiten von Stil und Vorlage).

:func:`sample_project` baut aus den Einstellungen eines Projekts (Stil, Farben,
Personen, Format …) ein kleines Beispielprojekt, in dem Tabelle, „Jetzt im Test“
und Produktleiste gleichzeitig zu sehen sind. Das Originalprojekt bleibt unverändert.
"""
from __future__ import annotations

import copy

from .model import Event, Project

#: Punkte je Produkt (reihum je Person); ergibt eine gemischte Rangliste
_POINTS = [(7, 8.5), (5, 6), (9, 7), (4, 6.5), (8, 8), (6, 3), (3, 5), (7, 7)]
_BRANDS = ["Marke A", "Marke B"]


def sample_project(project: Project) -> tuple[Project, float]:
    """``(beispielprojekt, zeitpunkt)``: Einstellungen von ``project`` mit Beispiel-Ereignissen."""
    p = Project()
    for k in ("title", "style", "blind_label", "fps", "width", "height", "table_seconds"):
        setattr(p, k, getattr(project, k))
    p.style_options = copy.deepcopy(project.style_options or {})
    p.layers = dict(project.layers or {})
    p.persons = copy.deepcopy(project.persons)
    n = max(2, min(int(project.product_count or 4), 8))
    p.product_count = n
    keys = [x.key for x in p.persons]
    ev: list[Event] = []
    t = 1.0
    for prod in range(1, n + 1):
        ev.append(Event(t, "test", product=prod))
        pts = _POINTS[(prod - 1) % len(_POINTS)]
        last = prod == n
        for i, key in enumerate(keys):     # Tabelle erscheint, sobald alle Personen gewertet haben
            ev.append(Event(t + 3 + i, "punkte", product=prod, person=key, points=pts[i % len(pts)]))
        if prod <= len(_BRANDS) and not last:
            ev.append(Event(t + 5, "aufloesung", product=prod, text=_BRANDS[prod - 1]))
        t += 10.0
    p.events = ev
    return p, max(e.t for e in ev) + 2.0
