import json
from pathlib import Path

import pytest

from discowars.model import (Event, Person, Project, check, export_csv, format_points, import_csv,
                                       load_any, load_project, project_from_csv, save_project)

DATA = Path(__file__).parent / "data" / "wertungen.csv"


def test_import_real_csv():
    ev = import_csv(DATA)
    assert len(ev) == 31
    assert [e.t for e in ev] == sorted(e.t for e in ev)
    first = ev[1]
    assert (first.kind, first.product, first.person, first.points) == ("punkte", 1, "A", 6)
    auf = [e for e in ev if e.kind == "aufloesung"]
    assert [e.text for e in auf] == ["Aldi", "Lidl", "Kaufland", "Netto", "Rewe", "Edeka", "Marke"]
    assert ev[0].quote.startswith("Okay")


def test_project_from_csv_defaults():
    p = project_from_csv(DATA)
    assert [(x.key, x.name) for x in p.persons] == [("A", "Sven"), ("B", "Lars")]
    assert p.product_count == 7
    assert p.style == "kreidetafel"
    assert check(p) == []


def test_json_roundtrip(tmp_path):
    p = project_from_csv(DATA)
    p.title = "Eistee"
    p.style_options = {"skala": 0.9, "akzent": "#112233"}
    p.persons.append(Person("C", "Max"))
    f = tmp_path / "x.punkte.json"
    save_project(p, f)
    q = load_project(f)
    assert q == p
    assert json.loads(f.read_text(encoding="utf-8"))["format"] == "discowars-punkte"
    assert load_any(f) == p


def test_load_ignores_unknown_and_fills_defaults(tmp_path):
    f = tmp_path / "a.punkte.json"
    f.write_text(json.dumps({"title": "T", "foo": 1, "events": [{"t": 1, "kind": "test", "product": "2", "bar": 3}]}),
                 encoding="utf-8")
    p = load_project(f)
    assert p.title == "T" and p.product_count == 7 and p.events[0].product == 2
    assert p.layers["tabelle"] is True


def test_load_rejects_foreign_format(tmp_path):
    f = tmp_path / "a.json"
    f.write_text(json.dumps({"format": "etwas-anderes"}), encoding="utf-8")
    with pytest.raises(ValueError):
        load_project(f)


def test_csv_roundtrip_and_float_points(tmp_path):
    ev = import_csv(DATA)
    ev.append(Event(500.5, "punkte", 3, "B", 7.5, quote="halbe"))
    f = tmp_path / "w.csv"
    export_csv(ev, f)
    back = import_csv(f)
    assert len(back) == len(ev)
    assert back[-1].points == 7.5
    assert back[1].points == 6 and isinstance(back[1].points, int)


def test_csv_errors(tmp_path):
    f = tmp_path / "w.csv"
    f.write_text("zeit;typ;produkt;person;punkte;text;zitat\n1;quatsch;1;;;;\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Zeile 2"):
        import_csv(f)
    f.write_text("zeit;typ;produkt;person;punkte;text;zitat\n# Kommentar;;;;;;\n1,5;punkte;1;A;7,5;;\n",
                 encoding="utf-8")
    ev = import_csv(f)
    assert ev[0].t == 1.5 and ev[0].points == 7.5


def test_format_points():
    assert format_points(7) == "7"
    assert format_points(7.0) == "7"
    assert format_points(7.5) == "7,5"
    assert format_points(None) == "–"


def _proj(events, n=2):
    return Project(product_count=n, events=events)


def test_check_warnings():
    ev = [
        Event(0, "test", 1),
        Event(5, "punkte", 1, "A", 6),
        Event(6, "punkte", 1, "B", 11),            # außerhalb 0..10
        Event(7, "test", 1),                       # doppelt
        Event(8, "punkte", 2, "A", 5),             # Nr. 2 ohne test, Lars fehlt
        Event(9, "ende"),
        Event(10, "aufloesung", 1, text=""),       # ohne Namen
        Event(200, "tabelle"),                     # nach Videoende
        Event(11, "punkte", 1, "X", 5),            # unbekannte Person
    ]
    w = check(_proj(ev), duration=100)
    text = "\n".join(w)
    assert "Nr. 2: kein „test“-Ereignis" in text
    assert "Nr. 2: Lars hat noch keine Punkte" in text
    assert "Lars gibt 11 Punkte (erlaubt 0..10)" in text
    assert "Nr. 1: 2 „test“-Ereignisse" in text
    assert "Auflösung von Nr. 1 ohne Namen" in text
    assert "nach dem Videoende" in text
    assert "unbekannte Person 'X'" in text
    # Lars' ungültige 11 zählt nicht als Wertung
    assert "Nr. 1: Lars hat noch keine Punkte" in text


def test_check_persons_and_products():
    p = Project(persons=[Person("A", "Sven")], product_count=1,
                events=[Event(0, "test", 1), Event(1, "punkte", 1, "A", 5), Event(2, "test", 3)])
    text = "\n".join(check(p))
    assert "mindestens zwei Personen" in text
    assert "Nr. 3 liegt außerhalb von 1..1" in text
