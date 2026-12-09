from pathlib import Path

import pytest

from discowars import vorgabe as V
from discowars.ai_prompt import build_prompt, parse_ai_reply
from discowars.model import Event, Person, Project, import_csv, load_project, save_project
from discowars.transcript import Segment

DATA = Path(__file__).parent / "data" / "wertungen.csv"


def _key(events):
    return [(round(e.t, 3), e.kind, e.product, e.person, e.points, e.text, e.quote) for e in events]


@pytest.fixture
def proj():
    p = Project(persons=[Person("A", "Sven"), Person("B", "Lars")])
    p.events = import_csv(DATA)
    return p


@pytest.mark.parametrize("writer", [V.to_text, V.to_json, V.to_xml])
def test_roundtrip_all_formats(proj, writer):
    v = V.parse_vorgabe(writer(proj), proj)
    assert _key(v.events) == _key(proj.sorted_events())
    assert V.meta_changes(proj, v.meta) == {}


def test_roundtrip_keeps_milliseconds_and_hours():
    p = Project(events=[Event(67.765, "test", product=1), Event(3725.5, "tabelle")])
    assert "1:07,765" in V.to_text(p) and "1:02:05,50" in V.to_text(p)
    assert _key(V.parse_text(V.to_text(p), p.persons).events) == _key(p.events)


@pytest.mark.parametrize("fmt", ["json", "xml", "text"])
def test_examples_parse(fmt):
    v = V.parse_vorgabe(V.EXAMPLES[fmt], Project())
    assert v.fmt == fmt
    assert [e.kind for e in v.events] == ["test", "punkte", "ende", "aufloesung", "tabelle"]
    assert v.meta["product_count"] == 7 and [p.name for p in v.meta["persons"]] == ["Sven", "Lars"]
    assert v.items[0].confidence == pytest.approx(0.9)
    assert "Nummer zwei" in v.items[0].reason
    assert v.events[1].person == "A" and v.events[1].points == 6


def test_text_format_is_forgiving_for_humans():
    text = """
    # Kommentar
    Titel: Eiskaffee-Wertung
    Personen: Sven, Lars, Max
    Produkte: 3
    Stil: LED-Anzeige

    0:05      Jetzt im Test 1
    [0:20]    punkte 1 sven 7,5
    0:22,5    wertung 1 rechts 8
    0:30      punkte 1 Max 7+   | halber Punkt mit +
    5:00      ende verkostung
    5:10      Auflösung 1 Gut & Günstig
    6:00      endstand
    """
    v = V.parse_text(text)
    assert v.errors == []
    assert v.meta["title"] == "Eiskaffee-Wertung"
    assert [p.key for p in v.meta["persons"]] == ["A", "B", "C"]
    assert v.meta["style"] == "led"
    ev = v.events
    assert [e.kind for e in ev] == ["test", "punkte", "punkte", "punkte", "ende", "aufloesung", "tabelle"]
    assert (ev[1].person, ev[1].points) == ("A", 7.5)
    assert (ev[2].person, ev[2].points) == ("B", 8)
    assert (ev[3].person, ev[3].points, ev[3].quote) == ("C", 7.5, "halber Punkt mit +")
    assert ev[5].text == "Gut & Günstig"


def test_text_errors_per_line_without_raising():
    text = "0:05 test 1\n0:10 punkte 1 Sven\n0:12 tanzen\nhallo welt\n0:20 punkte 1 Unbekannt 5\n0:30 punkte 1 A 11"
    v = V.parse_text(text, Project().persons)
    lines = [ln for ln, _ in v.errors]
    assert lines == [2, 3, 4, 5, 6]
    msgs = " ".join(m for _, m in v.errors)
    assert "unbekannter Typ" in msgs and "unbekannte Person" in msgs and "außerhalb" in msgs
    assert len(v.events) == 1
    with pytest.raises(ValueError, match="Zeile 2"):
        V.parse_text(text, Project().persons, strict=True)


def test_ai_reply_text_with_prose_around():
    reply = ("Hier ist die Liste:\n\n```\n0:05 test 1 (80%) | grund: „Nummer eins“\n"
             "0:40 punkte 1 Lars 6\n```\nIch hoffe, das hilft!")
    v = V.parse_vorgabe(reply, Project())
    assert v.fmt == "text"
    assert [e.kind for e in v.events] == ["test", "punkte"]
    assert v.items[0].confidence == pytest.approx(0.8) and v.items[0].reason == "„Nummer eins“"


def test_xml_variants():
    xml = """Gern! ```xml
    <?xml version="1.0"?>
    <discowars>
      <projekt><titel>WERTUNG 2</titel><produkte>5</produkte></projekt>
      <personen><person key="A">Sven</person><person key="B">Lars</person></personen>
      <ereignisse>
        <ereignis t="12.5" typ="Jetzt im Test" nr="1"/>
        <ereignis t="0:40" typ="punkte" nr="1" person="Lars" punkte="7,5" sicherheit="70%">
          <zitat>Siebeneinhalb</zitat>
        </ereignis>
        <ereignis t="1:00" typ="auflösung" nr="1">Aldi</ereignis>
      </ereignisse>
    </discowars>
    ```"""
    v = V.parse_vorgabe(xml, Project())
    assert v.fmt == "xml"
    assert v.meta["title"] == "WERTUNG 2" and v.meta["product_count"] == 5
    assert [(e.kind, e.person, e.points, e.text) for e in v.events] == [
        ("test", None, None, ""), ("punkte", "B", 7.5, ""), ("aufloesung", None, None, "Aldi")]
    assert v.events[1].quote == "Siebeneinhalb" and v.items[1].confidence == pytest.approx(0.7)


def test_xml_rejects_entities():
    with pytest.raises(ValueError):
        V.parse_vorgabe('<!DOCTYPE x [<!ENTITY a "b">]><discowars><ereignis t="1" typ="ende"/></discowars>')


@pytest.mark.parametrize("reply, msg", [
    ('{"projekt": {"produkte": 99}, "events": []}', "Produktanzahl"),
    ('{"projekt": {"stil": "Barock"}, "events": []}', "unbekannter Stil"),
    ('<discowars><ereignis t="1" typ="punkte" nr="1"/></discowars>', "Person fehlt"),
    ('{"events": [{"t": 1, "kind": "aufloesung", "product": 1}]}', "Markenname fehlt"),
])
def test_meta_and_event_errors(reply, msg):
    with pytest.raises(ValueError, match=msg):
        V.parse_vorgabe(reply, Project())


def test_meta_changes_and_apply():
    p = Project()
    meta = V.parse_vorgabe("titel: NEU\nproduktanzahl: 5\npersonen: A=Sven, B=Lars\n0:01 ende", p).meta
    ch = V.meta_changes(p, meta)
    assert ch == {"title": "NEU", "product_count": 5}
    V.apply_meta(p, ch)
    assert (p.title, p.product_count) == ("NEU", 5)


def test_parse_ai_reply_compat():
    assert parse_ai_reply("0:03 test 1") == [Event(3.0, "test", product=1)]


def test_prompt_variants():
    p = Project(events=[Event(5.0, "test", product=1)])
    segs = [Segment(1.0, 2.0, "Nummer eins", "A")]
    t = build_prompt(p, segs, source="video", context="Folge Eiskaffee, Sven links.", answer_format="xml",
                     include_events=True)
    assert "angehängte Video" in t and "TRANSKRIPT ([m:ss]" in t and "Video hat Vorrang" in t
    assert "Folge Eiskaffee, Sven links." in t
    assert "<discowars>" in t and "VOLLSTÄNDIGE" in t and 'typ="test"' in t
    assert "BISHERIGE EREIGNISLISTE" in t
    t2 = build_prompt(p, None, source="video", answer_format="text")
    assert "Kein Transkript" not in t2 and "punkte <Nr.> <Person> <Punkte>" in t2
    t3 = build_prompt(p, segs, answer_format="json")
    assert "BISHERIGE" not in t3 and '"events"' in t3 and "Lies das Transkript" in t3
    assert "HINWEISE ZU DIESER FOLGE" not in t3          # leerer Kontext-Baustein entfällt


def test_ai_options_saved_in_project(tmp_path):
    p = Project(ai={"context": "Eiskaffee", "source": "video", "format": "text", "include_events": True})
    f = tmp_path / "x.punkte.json"
    save_project(p, f)
    assert load_project(f).ai == p.ai
