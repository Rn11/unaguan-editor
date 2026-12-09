import pytest

from discowars import prompt_kit as PK
from discowars.model import Event, Person, Project
from discowars.transcript import Segment
from discowars.vorgabe import parse_vorgabe


@pytest.mark.parametrize("fmt", ["json", "xml", "text"])
def test_examples_in_prompt_are_valid_answers(fmt):
    p = Project(persons=[Person("L", "Lars"), Person("S", "Sven")])
    ph = PK.placeholders(p, answer_format=fmt)
    for ex in (ph["beispiel1"], ph["beispiel2"]):
        v = parse_vorgabe(ex, p)
        assert v.fmt == fmt and v.events
    one = parse_vorgabe(ph["beispiel1"], p).events
    assert [e.person for e in one if e.kind == "punkte"] == ["S", "L", "S"]   # Schlüssel des Projekts
    assert [e.points for e in one if e.kind == "punkte"] == [4, 6.5, 5]


def test_all_pillars_present_and_deterministic():
    p = Project(events=[Event(1, "test", product=1)])
    segs = [Segment(0, 1, "Nummer eins", "A")]
    t1 = PK.render(PK.PromptTemplate.universal(), p, segs, source="video", answer_format="json", context="X")
    t2 = PK.render(PK.PromptTemplate.universal(), p, segs, source="video", answer_format="json", context="X")
    assert t1 == t2
    for head in ("# ROLLE", "# AUFGABE", "# KONTEXT", "# AUSGABEFORMAT", "# GRENZEN", "# BEISPIEL 1",
                 "# BEISPIEL 2", "# SO NICHT", "# PRÜFE VOR DEM ANTWORTEN", "# HINWEISE ZU DIESER FOLGE"):
        assert head in t1
    assert "{" + "produkte}" not in t1 and "Nr. 1 bis Nr. 7" in t1


def test_template_roundtrip_and_unknown_placeholder(tmp_path):
    t = PK.PromptTemplate.universal()
    t.name = "Kurz"
    t.block("negativ").enabled = False
    t.block("rolle").text = "# ROLLE\nDu zählst {produkte} Produkte. {unbekannt}"
    t.blocks.insert(1, PK.Block("eigen1", "grenzen", "Marken", "# MARKEN\nNur Aldi oder Lidl."))
    path = PK.save_template(t, tmp_path)
    assert path.name == "Kurz.prompt.json"
    d = path.read_text(encoding="utf-8")
    assert "Du bist Schnitt-Assistenz" not in d          # unveränderte Texte werden nicht gespeichert
    back = PK.load_template(path)
    assert [b.id for b in back.blocks] == [b.id for b in t.blocks]
    assert not back.block("negativ").enabled and back.block("eigen1").title == "Marken"
    out = PK.render(back, Project(product_count=5), None, answer_format="json")
    assert "Du zählst 5 Produkte. {unbekannt}" in out and "Nur Aldi oder Lidl." in out and "SO NICHT" not in out
    assert PK.list_templates(tmp_path) == [("Kurz", path)]


def test_old_template_gets_new_builtin_blocks():
    t = PK.PromptTemplate.from_dict({"format": "discowars-prompt", "name": "Alt",
                                     "blocks": [{"id": "rolle"}, {"id": "aufgabe"}, {"id": "format"}]})
    ids = [b.id for b in t.blocks]
    assert ids[:3] == ["rolle", "aufgabe", "format"] and "grenzen" in ids
    assert not t.block("grenzen").enabled and t.block("daten").enabled


def test_broken_template_file(tmp_path):
    f = tmp_path / "x.prompt.json"
    f.write_text("{kaputt", encoding="utf-8")
    with pytest.raises(ValueError):
        PK.load_template(f)
    assert PK.list_templates(tmp_path) == []
    with pytest.raises(ValueError):
        PK.PromptTemplate.from_dict({"format": "etwas-anderes"})


def test_transcript_block_auto_and_parse_roundtrip():
    from discowars.vorgabe import TRANSCRIPT_MARKER, parse_vorgabe
    p = Project()
    t = PK.PromptTemplate.universal()
    assert TRANSCRIPT_MARKER in PK.render(t, p, source="video")              # automatisch bei Video
    assert TRANSCRIPT_MARKER not in PK.render(t, p, source="video", with_transcript=False)
    old = PK.PromptTemplate.from_dict({"name": "alt", "blocks": [{"id": "rolle"}]})
    assert old.block("transkript").enabled                                      # alte Vorlagen: Schalter wirkt
    v = parse_vorgabe('{"ereignisse": []}\n' + TRANSCRIPT_MARKER + "\n1\n00:00:01,000 --> 00:00:02,000\n"
                      "[Sven] Hallo\n", p)
    assert v.transcript and v.transcript[0].speaker == "A"
