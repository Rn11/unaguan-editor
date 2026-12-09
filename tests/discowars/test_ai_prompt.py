import json

import pytest

from discowars.ai_prompt import build_prompt, parse_ai_reply
from discowars.model import Event, Person, Project, import_csv
from discowars.transcript import Segment
from pathlib import Path

DATA = Path(__file__).parent / "data" / "wertungen.csv"


def test_build_prompt_contains_format_persons_and_transcript():
    p = Project(persons=[Person("A", "Sven"), Person("B", "Lars")])
    segs = [Segment(0.0, 3.0, " Okay, Nummer 1.", "SPEAKER_00"), Segment(65.2, 66.0, "Ich gebe eine Sieben.", "A")]
    text = build_prompt(p, segs)
    assert '"events"' in text and '"kind"' in text
    assert '"A" = Sven' in text and '"B" = Lars' in text
    assert "[0:00] SPEAKER_00: Okay, Nummer 1." in text
    assert "[1:05] Sven: Ich gebe eine Sieben." in text
    assert "AUSSCHLIESSLICH" in text
    assert "Korrektur" in text
    assert "Kein Transkript" in build_prompt(p, None)


def test_roundtrip_all_events():
    events = import_csv(DATA)
    payload = {"events": [{"t": e.t, "kind": e.kind, "product": e.product, "person": e.person,
                           "points": e.points, "text": e.text, "quote": e.quote} for e in events]}
    reply = "Hier ist das Ergebnis:\n```json\n" + json.dumps(payload, ensure_ascii=False) + "\n```\nViel Spaß!"
    got = parse_ai_reply(reply)
    assert [(e.t, e.kind, e.product, e.person, e.points, e.text) for e in got] == \
           [(e.t, e.kind, e.product, e.person, e.points, e.text) for e in events]


def test_tolerant_parsing():
    p = Project()
    reply = """Klar! {"events": [
      {"t": "1:05,5", "kind": "Jetzt im Test", "product": "Nr. 2", "foo": 1},
      {"t": "75", "typ": "Punkte", "produkt": 2, "person": "Lars", "punkte": "7,5"},
      {"t": 80, "kind": "Ende Verkostung"},
      {"t": "1:30", "kind": "Auflösung", "product": 2, "text": "Aldi"},
      {"t": "0:01:40", "kind": "Endstand"},
    ]} Ende."""
    ev = parse_ai_reply(reply, p)
    assert [e.kind for e in ev] == ["test", "punkte", "ende", "aufloesung", "tabelle"]
    assert ev[0].t == pytest.approx(65.5) and ev[0].product == 2
    assert ev[1].person == "B" and ev[1].points == 7.5
    assert ev[3].text == "Aldi" and ev[4].t == 100


def test_list_without_wrapper():
    ev = parse_ai_reply('[{"t": 3, "kind": "test", "product": 1}]')
    assert ev == [Event(3.0, "test", product=1)]


@pytest.mark.parametrize("reply, msg", [
    ("", "leer"),
    ("Ich kann das nicht.", "weder gültiges JSON"),
    ("{kaputt", "kein gültiges JSON"),
    ('{"foo": []}', "events"),
    ('{"events": [{"t": 1, "kind": "tanzen"}]}', r"Ereignis 1.*unbekannter Typ"),
    ('{"events": [{"t": 1, "kind": "punkte", "product": 1, "person": "A"}]}', "Punkte fehlen"),
    ('{"events": [{"t": 1, "kind": "punkte", "product": 1, "person": "A", "points": 12}]}', "außerhalb"),
    ('{"events": [{"t": "x:y", "kind": "test", "product": 1}]}', "ungültige Zeit"),
    ('{"events": [{"t": 1, "kind": "test"}]}', "Produktnummer fehlt"),
])
def test_errors_are_german_valueerrors(reply, msg):
    with pytest.raises(ValueError, match=msg):
        parse_ai_reply(reply)
