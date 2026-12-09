"""Tests für discowars.transcript (regelbasierte Ereignis-Vorschläge)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from discowars import transcript as T
from discowars.transcript import (
    Segment,
    load_transcript,
    parse_transcript_text,
    suggest_events,
)

DATA = Path(__file__).parent / "data"
MOUNT = Path("/mnt/project-files/punktetabelle/")


def _model():
    try:
        from discowars import model
        return model
    except ImportError:  # model.py entsteht parallel
        return None


def _project(**kw):
    m = _model()
    if m is not None:
        return m.Project(**kw)

    class P:  # Stand-in mit den Feldern, die transcript.py braucht
        def __init__(self, persons=None, product_count=7):
            self.persons = persons or [type("X", (), {"key": "A", "name": "Sven"})(),
                                       type("X", (), {"key": "B", "name": "Lars"})()]
            self.product_count = product_count
    return P(**kw)


def _truth(path: Path):
    m = _model()
    if m is not None:
        return m.import_csv(path)
    import csv
    out = []
    with open(path, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f, delimiter=";"):
            out.append(T._FallbackEvent(
                t=float(r["zeit"]), kind=r["typ"], product=int(r["produkt"]) if r["produkt"] else None,
                points=float(r["punkte"].replace(",", ".")) if r["punkte"] else None, text=r["text"]))
    return out


def _segs(*lines: tuple[float, str], speaker: str = "") -> list[Segment]:
    return [Segment(t, t + 2.0, txt, speaker) for t, txt in lines]


def _kinds(sugs, kind):
    return [s.event for s in sugs if s.event.kind == kind]


# ---------------------------------------------------------------------------
# Laden
# ---------------------------------------------------------------------------

def test_load_whisper_json_list_and_dict(tmp_path):
    segs = [{"start": 1.0, "end": 2.5, "text": " Nummer 1.",
             "words": [{"s": 1.0, "e": 1.4, "w": " Nummer"}, {"s": 1.5, "e": 2.0, "w": " 1."}]},
            {"start": 3.0, "end": 4.0, "text": "Hallo", "speaker": "SPEAKER_01",
             "words": [{"start": 3.0, "end": 3.5, "word": "Hallo"}]}]
    p1 = tmp_path / "a.json"
    p1.write_text(json.dumps(segs), encoding="utf-8")
    p2 = tmp_path / "b.json"
    p2.write_text(json.dumps({"language": "de", "segments": segs}), encoding="utf-8-sig")
    for p in (p1, p2):
        got = load_transcript(p)
        assert [s.text for s in got] == ["Nummer 1.", "Hallo"]
        assert got[0].words[1] == (1.5, 2.0, "1.")
        assert got[1].speaker == "SPEAKER_01" and got[1].words[0][2] == "Hallo"


def test_load_srt_cp1252(tmp_path):
    srt = ("1\r\n00:00:01,000 --> 00:00:03,500\r\nIch gebe dem eine Fünf.\r\n\r\n"
           "2\r\n00:01:02,250 --> 00:01:04,000\r\n[SPEAKER_00]: Zweite\r\nZeile\r\n\r\n")
    p = tmp_path / "x.srt"
    p.write_bytes(srt.encode("cp1252"))
    got = load_transcript(p)
    assert len(got) == 2
    assert got[0].start == 1.0 and got[0].end == 3.5 and got[0].text == "Ich gebe dem eine Fünf."
    assert got[1].start == 62.25 and got[1].text == "Zweite Zeile" and got[1].speaker == "SPEAKER_00"


def test_load_vtt(tmp_path):
    vtt = ("WEBVTT\n\nNOTE test\n\ncue-1\n00:05.000 --> 00:07.000\n<v Lars>Ich bin bei einer 6.</v>\n\n"
           "01:00:00.500 --> 01:00:01.000 align:start\nEnde\n")
    p = tmp_path / "x.vtt"
    p.write_text(vtt, encoding="utf-8")
    got = load_transcript(p)
    assert [(s.start, s.text, s.speaker) for s in got] == [(5.0, "Ich bin bei einer 6.", "Lars"), (3600.5, "Ende", "")]


def test_load_txt_variants(tmp_path):
    txt = "[00:01:23] Nummer 2.\n1:30 Ich gebe da eine Sieben\nweiter ohne Zeit\n(0:01:40.5) - Prost\n"
    p = tmp_path / "x.txt"
    p.write_text(txt, encoding="utf-8")
    got = load_transcript(p)
    assert [s.start for s in got] == [83.0, 90.0, 100.5]
    assert got[0].end == 90.0
    assert got[1].text == "Ich gebe da eine Sieben weiter ohne Zeit"
    assert got[2].text == "Prost" and got[2].end > got[2].start


def test_parse_text_sniffs_format():
    assert parse_transcript_text('[{"start":0,"end":1,"text":"a"}]')[0].text == "a"
    assert parse_transcript_text("00:00:01,000 --> 00:00:02,000\nb\n")[0].text == "b"
    assert parse_transcript_text("0:05 c")[0].start == 5.0


# ---------------------------------------------------------------------------
# Regeln
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text,points", [
    ("Ich gebe dem eine 7.", 7),
    ("Ich gebe da eine Sechs, also ich finde den besser.", 6),
    ("Also ich bin da auch bei einer 6 wieder.", 6),
    ("Da gehe ich auch wieder auf eine 5, genau wie beim ersten.", 5),
    ("Ich würde dem auch eine Vier geben.", 4),
    ("Das ist für mich eine Zehn.", 10),
    ("Ich gebe dem eine Fünfeinhalb.", 5.5),
    ("Ich gebe dem eine 6,5.", 6.5),
    ("Ich bin bei einer sechs einhalb.", 6.5),
    ("Ich gebe dem 8 Punkte.", 8),
    ("Von mir kriegt der eine Eins.", 1),
])
def test_rating_patterns(text, points):
    sugs = suggest_events(_segs((0, "Nummer 1."), (10, text)), _project())
    pts = _kinds(sugs, "punkte")
    assert [(e.product, e.points) for e in pts] == [(1, points)]
    s = next(s for s in sugs if s.event.kind == "punkte")
    assert 0 < s.confidence <= 1 and s.reason


@pytest.mark.parametrize("text", [
    "Der kostet 1,99 Euro.",
    "Das gibt es seit zwei Jahren, eine 5 Euro Packung.",
    "Ich habe den vor zwei Jahren schon mal getrunken.",
    "Wahrscheinlich wenn ich noch einen Schluck nehme, ist das dann schon wieder eine Drei.",
    "Entweder zwei oder sieben wird das Markenprodukt sein.",
    "Der schmeckt wie Nummer 3.",
    "Wir haben 3 Sorten probiert.",
    "Ich gebe dem eine 12.",
])
def test_no_false_alarms(text):
    sugs = suggest_events(_segs((0, "Nummer 1."), (10, text)), _project())
    assert _kinds(sugs, "punkte") == []
    assert [e.product for e in _kinds(sugs, "test")] == [1]


def test_single_word_answer_after_question():
    sugs = suggest_events(_segs((0, "Nummer 1."), (10, "Hast du schon eine Bewertung?"), (12, "Sechs.")), _project())
    s = [s for s in sugs if s.event.kind == "punkte"]
    assert [(x.event.points, x.confidence >= 0.6) for x in s] == [(6, True)]


def test_product_switches_and_last_and_implicit():
    sugs = suggest_events(_segs(
        (0, "Okay, fangen wir mal an mit Nummer 1."),
        (5, "Ich gebe dem eine 6."), (7, "Ich bin bei einer 5."),
        (10, "Fahren wir fort mit Nummer 2."),
        (15, "Ich gebe dem eine 7."), (17, "Ich gebe dem eine 8."),
        (20, "Darauf stoßen wir an."),
        (25, "Das ist für mich eine Vier."), (27, "Ich würde dem auch eine Vier geben."),
        (30, "Okay, probieren wir mal den Letzten."),
        (35, "Ich gebe dem eine Acht."), (37, "Ich gebe dem eine Sieben."),
        (40, "Boah, ich glaube ich muss auch auf eine Sieben runter."),
    ), _project(product_count=4))
    tests = _kinds(sugs, "test")
    assert [e.product for e in tests] == [1, 2, 3, 4]
    assert [e.t for e in tests] == pytest.approx([0, 10, 20, 30], abs=1.0)
    implicit = next(s for s in sugs if s.event.kind == "test" and s.event.product == 3)
    assert implicit.confidence < 0.6
    pts = [(e.product, e.points) for e in _kinds(sugs, "punkte")]
    assert pts == [(1, 6), (1, 5), (2, 7), (2, 8), (3, 4), (3, 4), (4, 8), (4, 7), (4, 7)]
    corr = [s for s in sugs if s.event.kind == "punkte"][-1]
    assert "Korrektur" in corr.reason


def test_resolution_phase():
    sugs = suggest_events(_segs(
        (0, "Nummer 1."), (5, "Ich gebe dem eine 6."),
        (100, "Ihr wollt wahrscheinlich die Auflösung haben."),
        (105, "Nummer eins ist Aldi."), (108, "Der nächste ist Lidl."),
        (110, "Ich hätte jetzt Aldi, Lidl erwartet."),
        (112, "Die drei ist Kaufland, dann ist der nächste Nitto."),
        (120, "Die Nummer fünf ist Rewe."), (122, "Rewe."),
        (125, "Danach kommt Edeka."), (130, "Und zuletzt die Marke."),
        (140, "Am schlechtesten bewertet ist Edeka, insgesamt nur acht Punkte."),
        (150, "Die Marke hatte einen Literpreis von 10,39 Euro, mit 14 Punkten."),
    ), _project())
    assert len(_kinds(sugs, "ende")) == 1
    res = [(e.product, e.text) for e in _kinds(sugs, "aufloesung")]
    assert res == [(1, "Aldi"), (2, "Lidl"), (3, "Kaufland"), (4, "Netto"), (5, "Rewe"), (6, "Edeka"), (7, "Marke")]
    netto = next(s for s in sugs if s.event.text == "Netto")
    assert netto.confidence < 0.7 and "unscharf" in netto.reason
    assert len(_kinds(sugs, "tabelle")) == 1
    assert [e.points for e in _kinds(sugs, "punkte")] == [6]   # keine Punkte nach der Auflösung


def test_person_from_speaker_and_other_person_guess():
    segs = [Segment(0, 1, "Nummer 1."),
            Segment(5, 6, "Ich gebe dem eine 6.", "Sven"),
            Segment(8, 9, "Ich bin bei einer 5.", "SPEAKER_07"),
            Segment(10, 11, "Nummer 2."),
            Segment(12, 13, "Ich gebe dem eine 7.", "SPEAKER_01"),
            Segment(14, 15, "Ich gebe dem eine 8.", "SPEAKER_02")]
    sugs = [s for s in suggest_events(segs, _project(), speaker_map={"SPEAKER_01": "B"}) if s.event.kind == "punkte"]
    assert [s.event.person for s in sugs] == ["A", "B", "B", "A"]
    assert sugs[1].confidence < sugs[0].confidence and "andere Person" in sugs[1].reason
    # ganz ohne Sprecher bleibt die Person leer
    plain = suggest_events([Segment(s.start, s.end, s.text) for s in segs], _project())
    assert all(s.event.person is None for s in plain if s.event.kind == "punkte")


def test_events_are_model_events_when_available():
    m = _model()
    if m is None:
        pytest.skip("model.py noch nicht vorhanden")
    sugs = suggest_events(_segs((0, "Nummer 1."), (3, "Ich gebe dem eine 7.")), m.Project())
    assert all(isinstance(s.event, m.Event) for s in sugs)


# ---------------------------------------------------------------------------
# Güte gegen die geprüften Wertungen
# ---------------------------------------------------------------------------

def _assert_quality(transcript: Path, truth_csv: Path, until: float | None = None):
    segs = load_transcript(transcript)
    truth = _truth(truth_csv)
    if until is not None:
        segs = [s for s in segs if s.start < until]
        truth = [e for e in truth if e.t < until]
    sugs = suggest_events(segs, _project())
    res = T.evaluate(sugs, truth, tolerance=4.0)
    print({k: (round(v["recall"], 2), round(v["precision"], 2)) for k, v in res.items()})
    assert res["punkte"]["recall"] >= 0.9
    assert res["punkte"]["precision"] >= 0.85
    assert res["test"]["recall"] >= 0.85 and res["test"]["precision"] >= 0.85
    assert res["aufloesung"]["recall"] >= 0.85 and res["aufloesung"]["precision"] >= 0.85
    assert res["ende"]["tp"] == 1
    # ohne Wort-Zeitstempel (z. B. SRT) muss es genauso klappen
    for s in segs:
        s.words = []
    res2 = T.evaluate(suggest_events(segs, _project()), truth, tolerance=4.0)
    assert res2["punkte"]["recall"] >= 0.9 and res2["test"]["recall"] >= 0.85
    return res


def test_quality_on_embedded_excerpt():
    _assert_quality(DATA / "blindtest_auszug.json", DATA / "blindtest_wertungen.csv", until=430)


def test_quality_on_full_transcript():
    tr, wt = MOUNT / "transkript.json", MOUNT / "wertungen.csv"
    try:
        ok = tr.is_file() and wt.is_file()
    except OSError:
        ok = False
    if not ok:
        pytest.skip("/mnt/project-files nicht erreichbar")
    _assert_quality(tr, wt)


# ---------------------------------------------------------------------------
# Optionale Transkription
# ---------------------------------------------------------------------------

def test_transcribe_without_faster_whisper(monkeypatch):
    import builtins
    real_import = builtins.__import__

    def fake_import(name, *a, **kw):
        if name.startswith("faster_whisper"):
            raise ImportError("nicht installiert")
        return real_import(name, *a, **kw)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    assert T.transcription_available() is False
    with pytest.raises(RuntimeError, match="pip install faster-whisper"):
        T.transcribe("video.mp4")
