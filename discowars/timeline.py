"""Zeitlicher Zustand eines Projekts: Punkte, Rangfolge, Tabellen-Fenster, Animationen.

Intern für render/package (Port der Klasse ``Modell`` aus dem Prototyp).
"""
from __future__ import annotations

import bisect
import math

from .model import EVENT_KINDS, Project, format_points

#: Animationsdauern (Sekunden) – müssen zu den Zeichenfunktionen passen.
RANK_ANIM = 0.8      # Zeilen tauschen
NEW_ROW_ANIM = 0.6   # neue Zeile schiebt sich ein
POP_ANIM = 0.9       # neue Punkte "poppen"
FLIP_ANIM = 0.6      # Auflösung färbt Namen
FADE = 0.35          # Tabelle ein-/ausblenden
BADGE_IN = 0.5
BADGE_OUT = 0.4
FINAL_TABLE = 14.0   # Endstand nach letzter Auflösung/"tabelle"


def ease(x):
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3


def ease_io(x):
    x = max(0.0, min(1.0, x))
    return 3 * x * x - 2 * x * x * x


def back(x):
    """Ease mit Überschwingen."""
    x = max(0.0, min(1.0, x))
    c1 = 1.70158
    c3 = c1 + 1
    return 1 + c3 * (x - 1) ** 3 + c1 * (x - 1) ** 2


class Timeline:
    def __init__(self, project: Project):
        self.project = project
        self.persons = [p.key for p in project.persons]
        ev = [e for e in project.sorted_events() if e.kind in EVENT_KINDS]
        ev = [e for e in ev if not (e.kind in ("test", "punkte", "aufloesung") and e.product is None)]
        ev = [e for e in ev if not (e.kind == "punkte" and (e.points is None or e.person is None))]
        self.ev = ev
        self.times = [e.t for e in ev]
        nums = {e.product for e in ev if e.product is not None}
        self.products = sorted(set(range(1, max(0, project.product_count) + 1)) | nums)
        self._pidx = {p: i for i, p in enumerate(self.products)}
        self.ende = next((e.t for e in ev if e.kind == "ende"), math.inf)
        self.rangwechsel = [e.t for e in ev if e.kind == "punkte"]
        self.tests = [e.t for e in ev if e.kind == "test"]
        self._test_nr = [e.product for e in ev if e.kind == "test"]
        self.first_test = self.tests[0] if self.tests else None
        self.last_t = max(self.times) if self.times else 0.0
        self._cache: dict = {}
        self._verlauf: dict = {}        # (Produkt, Person) -> (Zeiten, Punkte)
        for e in ev:
            if e.kind == "punkte":
                zeiten, pkt = self._verlauf.setdefault((e.product, e.person), ([], []))
                zeiten.append(e.t)
                pkt.append(e.points)
        win = []
        erste = {k: v[0][0] for k, v in self._verlauf.items()}
        for e in ev:
            if e.kind == "punkte":
                # haben alle Personen dieses Produkt (bis 0,01 s danach) bewertet?
                if all(erste.get((e.product, w), math.inf) <= e.t + 0.01 for w in self.persons):
                    win.append([e.t + 0.6, e.t + project.table_seconds])
        if self.ende < math.inf:
            last = max([e.t for e in ev if e.kind in ("aufloesung", "tabelle")] + [self.ende])
            win.append([self.ende, last + FINAL_TABLE])
        win.sort()
        self.fenster: list[list[float]] = []
        for a, b in win:
            if self.fenster and a <= self.fenster[-1][1] + 1.0:
                self.fenster[-1][1] = max(self.fenster[-1][1], b)
            else:
                self.fenster.append([a, b])

    # ------------------------------------------------------------ Zustand
    def _upto(self, t):
        return self.ev[:bisect.bisect_right(self.times, t)]

    def _merken(self, art: str, t, fn):
        """Zustand bei ``t``, gemerkt bis zum nächsten Ereignis (Ergebnis nicht verändern!)."""
        i = bisect.bisect_right(self.times, t)
        out = self._cache.get((art, i))
        if out is None:
            out = fn(self.ev[:i])
            if len(self._cache) > 64:
                self._cache.clear()
            self._cache[(art, i)] = out
        return out

    def punkte(self, t):
        """({(produkt, person): punkte}, {(produkt, person): zeit der letzten Änderung})"""
        def fn(ev):
            s, chg = {}, {}
            for e in ev:
                if e.kind == "punkte":
                    s[(e.product, e.person)] = e.points
                    chg[(e.product, e.person)] = e.t
            return s, chg
        return self._merken("punkte", t, fn)

    def verlauf(self, p, w, t):
        zeiten, pkt = self._verlauf.get((p, w), ((), ()))
        return list(pkt[:bisect.bisect_right(zeiten, t)])

    def namen(self, t):
        return self._merken("namen", t, lambda ev: {e.product: (e.text, e.t) for e in ev if e.kind == "aufloesung"})

    def aktuell(self, t):
        if t >= self.ende:
            return None
        i = bisect.bisect_right(self.tests, t)
        return (self._test_nr[i - 1], self.tests[i - 1]) if i else None

    def rangliste(self, t):
        def fn(_ev):
            s, chg = self.punkte(t)
            ps = [p for p in self.products if any((p, w) in s for w in self.persons)]
            tot = {p: sum(s.get((p, w), 0) for w in self.persons) for p in ps}
            order = sorted(ps, key=lambda p: (-tot[p], self._pidx[p]))
            return order, s, tot, chg
        return self._merken("rangliste", t, fn)

    def sichtbar(self, t):
        """0..1 Deckkraft der Tabelle."""
        for a, b in self.fenster:
            if a - FADE <= t <= b + FADE:
                return min(1, (t - a + FADE) / FADE, (b + FADE - t) / FADE)
        return 0.0

    def anzeige_name(self, p, namen):
        return namen[p][0] if p in namen else self.project.product_label(p)

    def zeilen(self, t):
        """Zustand aller Tabellenzeilen inkl. Animation (für alle Stile gleich)."""
        i = bisect.bisect_right(self.rangwechsel, t)
        last = self.rangwechsel[i - 1] if i else -99
        prog = ease_io((t - last) / RANK_ANIM)
        prev_order = self.rangliste(last - 0.01)[0]
        order, s, tot, chg = self.rangliste(t)
        namen = self.namen(t)
        cur = self.aktuell(t)
        out = []
        for new_i, p in enumerate(order):
            old_i = prev_order.index(p) if p in prev_order else None
            if old_i is None:
                yi, k = new_i, ease((t - last) / NEW_ROW_ANIM)
            else:
                yi, k = old_i + (new_i - old_i) * prog, 1.0
            flip = namen.get(p, (None, -99))[1]
            out.append({"p": p, "yi": yi, "k": k, "rank": new_i + 1, "tot": tot[p],
                        "tot_s": format_points(tot[p]),
                        "name": self.anzeige_name(p, namen), "aufgedeckt": p in namen,
                        "flip": 1 - ease((t - flip) / FLIP_ANIM) if p in namen else 0, "flip_t": flip,
                        "pkt": {w: s.get((p, w)) for w in self.persons},
                        "pop": {w: 1 - ease((t - chg.get((p, w), -99)) / POP_ANIM) for w in self.persons},
                        "chg": chg,
                        "cur": bool(cur and cur[0] == p)})
        return out

    # ------------------------------------------------------------ Animationsfenster
    def anim_intervals(self, layer: str) -> list[tuple[float, float]]:
        """Zeitspannen, in denen sich die Ebene ohne neues Ereignis verändert (Animation)."""
        iv = []
        for e in self.ev:
            if layer == "tabelle":
                if e.kind == "punkte":
                    iv.append((e.t, e.t + max(POP_ANIM, RANK_ANIM, NEW_ROW_ANIM)))
                elif e.kind == "aufloesung":
                    iv.append((e.t, e.t + FLIP_ANIM))
            elif layer == "jetzt_im_test":
                if e.kind == "test":
                    iv.append((e.t, e.t + BADGE_IN))
                elif e.kind == "ende" and e.t == self.ende:
                    iv.append((e.t, e.t + BADGE_OUT))
            elif layer == "produktleiste":
                if e.kind == "aufloesung":
                    iv.append((e.t, e.t + FLIP_ANIM))
        if layer == "tabelle":
            for a, b in self.fenster:
                iv.append((a - FADE, a))
                iv.append((b, b + FADE))
        return iv

    def boundaries(self, layer: str) -> list[float]:
        """Alle Zeitpunkte, an denen sich das Bild der Ebene sprunghaft ändern kann."""
        pts = set(self.times)
        for a, b in self.anim_intervals(layer):
            pts.add(a)
            pts.add(b)
        return sorted(pts)
