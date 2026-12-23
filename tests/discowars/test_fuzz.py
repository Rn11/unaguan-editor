"""Fuzz-Tests: kaputte, fremde und bösartige Eingaben dürfen nie abstürzen.

Erlaubt ist nur ``ValueError`` (bzw. ``OSError`` beim Dateizugriff) mit deutscher Meldung.
Was erfolgreich geladen wurde, muss danach überall funktionieren (Prüfen, Text/JSON/XML,
Zeichnen, Export-Planung, Speichern und Wiederladen).

Tiefe über ``FUZZ_EXAMPLES`` (Standard 300, z. B. ``FUZZ_EXAMPLES=5000`` für eine lange Runde).
"""
from __future__ import annotations

import json
import math
import os
from xml.sax.saxutils import quoteattr

import pytest

hypothesis = pytest.importorskip("hypothesis")
from hypothesis import HealthCheck, example, given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

from discowars import model as M  # noqa: E402
from discowars import package, presets, prompt_kit, render, transcript, vorgabe  # noqa: E402

N = int(os.environ.get("FUZZ_EXAMPLES", "300"))
FUZZ = settings(max_examples=N, deadline=None, database=None,
                suppress_health_check=list(HealthCheck))

# ---------------------------------------------------------------- Bausteine
NASTY_STR = ["", " ", "7", "7,5", "7+", "½", "-1", "1e999", "-1e999", "nan", "NaN", "inf", "Infinity", "1:02",
             "99999999999:00", "1:2:3:4", "9" * 5000, "A", "B", "links", "rechts", "Sven", "punkte", "test",
             "aufloesung", "auflösung", "ende", "tabelle", "Endstand", "{n}", "{n.foo}", "{n[0]}",
             "{n:>99999999}", "{", "\x00", "\ud800", "a\x00b.mp4", "C:\\nicht\\da.mp4", "x" * 3000, "😀" * 10]
scalar = st.one_of(
    st.none(), st.booleans(), st.integers(-10**4, 10**4), st.integers(-10**400, 10**400),
    st.floats(allow_nan=True, allow_infinity=True), st.text(max_size=15), st.sampled_from(NASTY_STR))
any_json = st.recursive(scalar, lambda c: st.one_of(st.lists(c, max_size=4),
                                                    st.dictionaries(st.text(max_size=6), c, max_size=4)),
                        max_leaves=20)
EV_KEYS = ["t", "kind", "product", "person", "points", "text", "quote"]
event_dict = st.one_of(
    st.fixed_dictionaries({"t": scalar, "kind": st.sampled_from(list(M.EVENT_KINDS) + ["quatsch", 5])},
                          optional={k: scalar for k in ("product", "person", "points", "text", "quote")}),
    st.dictionaries(st.sampled_from(EV_KEYS), scalar, max_size=7), any_json)
project_dict = st.fixed_dictionaries(
    {"format": st.sampled_from(["discowars-punkte", None])},
    optional={
        "title": scalar, "blind_label": st.one_of(scalar, st.sampled_from(["Nr. {n}", "{n.x}", "{n:>9999}"])),
        "style": st.one_of(scalar, st.sampled_from(["kreidetafel", "led", "karte"])), "video": scalar,
        "product_count": scalar, "width": scalar, "height": scalar, "fps": scalar, "table_seconds": scalar,
        "persons": st.one_of(any_json, st.lists(st.fixed_dictionaries({"key": scalar}, optional={"name": scalar}),
                                                max_size=4)),
        "layers": any_json, "style_options": any_json, "ai": any_json,
        "transcript": st.one_of(any_json, st.lists(st.dictionaries(st.sampled_from(["start", "end", "text",
                                                                                    "speaker"]), scalar))),
        "events": st.one_of(any_json, st.lists(event_dict, max_size=8)),
    })


def _use_everywhere(p: M.Project) -> None:
    """Alles, was die App mit einem geladenen Projekt macht, darf nicht abstürzen."""
    M.check(p, duration=120.0)
    vorgabe.to_text(p)
    vorgabe.to_json(p)
    vorgabe.to_xml(p)
    for t in (0.0, 2.5, 30.0):
        render.render_frame(p, t)
    package.layer_intervals(p)
    package.anleitung(p)
    transcript.to_srt(transcript.segments_from_dicts(p.transcript))
    again = M.Project.from_dict(json.loads(json.dumps(p.to_dict(), allow_nan=False)))
    assert len(again.events) == len(p.events)


def _small(p: M.Project) -> M.Project:
    # Zeichnen in voller Größe kostet nur Zeit, die Grenzen prüft from_dict
    p.width, p.height = min(p.width, 320), min(p.height, 180)
    return p


# ---------------------------------------------------------------- Projektdatei
@FUZZ
@given(project_dict)
def test_project_from_dict_never_crashes(d):
    try:
        p = M.Project.from_dict(d)
    except ValueError:
        return
    _use_everywhere(_small(p))


@FUZZ
@given(st.one_of(st.binary(max_size=400), any_json.map(lambda x: json.dumps(x).encode()),
                 project_dict.map(lambda d: json.dumps(d).encode("utf-16"))))
def test_load_any_file(tmp_path_factory, raw):
    d = tmp_path_factory.mktemp("f")
    for name in ("x.punkte.json", "x.csv"):
        f = d / name
        f.write_bytes(raw)
        try:
            p = M.load_any(f)
        except (ValueError, OSError):
            continue
        _use_everywhere(_small(p))


@FUZZ
@given(st.lists(st.lists(st.sampled_from(NASTY_STR[:30] + [";", "zeit", "typ", "produkt", "punkte"]),
                         min_size=1, max_size=7).map(";".join), max_size=6).map("\n".join))
def test_import_csv_rows(tmp_path_factory, body):
    f = tmp_path_factory.mktemp("c") / "w.csv"
    f.write_text("zeit;typ;produkt;person;punkte;text;zitat\n" + body, encoding="utf-8")
    try:
        p = M.load_any(f)
    except ValueError:
        return
    _use_everywhere(_small(p))


# ---------------------------------------------------------------- KI-Antworten
meta_dict = st.dictionaries(st.sampled_from(["titel", "personen", "produkte", "stil", "bezeichnung",
                                             "endstanddauer"]), st.one_of(scalar, any_json), max_size=4)
ai_event = st.dictionaries(st.sampled_from(["t", "zeit", "kind", "typ", "product", "produkt", "person", "points",
                                            "punkte", "text", "marke", "quote", "sicherheit", "grund"]),
                           scalar, max_size=9)
TEXT_TOKENS = ["0:01", "1:02,5", "99999999:00", "1e999", "9" * 30 + ":00", "test", "punkte", "ende", "auflösung",
               "endstand", "1", "3", "999999999999", "A", "B", "Sven", "Lars", "7", "7,5", "nan", "inf", "11", "-1",
               "|", "Zitat", "Titel:", "Produkte:", "Personen:", "Stil:", "Bezeichnung:", "{n}", "{", "sicher", "?",
               "#", "x" * 300, "<", ">", "```", "=== TRANSKRIPT (SRT) ===", "00:00:01,000 --> 00:00:02,000", "\n"]


def _apply_vorgabe(v: vorgabe.Vorgabe) -> None:
    p = M.Project()
    vorgabe.meta_changes(p, v.meta)
    vorgabe.apply_meta(p, v.meta)
    p.events = v.events
    p.transcript = transcript.segments_to_dicts(v.transcript or [])
    _use_everywhere(_small(p))


@FUZZ
@given(st.lists(st.one_of(ai_event, any_json), max_size=5), meta_dict)
def test_ai_json(items, meta):
    text = "Hier die Wertung:\n```json\n" + json.dumps({"projekt": meta, "events": items}) + "\n```"
    try:
        v = vorgabe.parse_vorgabe(text, M.Project())
    except ValueError:
        return
    _apply_vorgabe(v)


@FUZZ
@given(st.lists(ai_event, max_size=4), st.dictionaries(st.sampled_from(["titel", "produkte", "stil"]),
                                                       st.text(max_size=8), max_size=3))
def test_ai_xml(items, meta):
    attrs = lambda d: " ".join(f"{k}={quoteattr(str(v))}" for k, v in d.items())  # noqa: E731
    text = (f"<vorgabe><projekt {attrs(meta)}/>"
            + "".join(f"<ereignis {attrs(e)}/>" for e in items) + "</vorgabe>")
    try:
        v = vorgabe.parse_vorgabe(text, M.Project())
    except ValueError:
        return
    _apply_vorgabe(v)


@FUZZ
@given(st.lists(st.lists(st.sampled_from(TEXT_TOKENS), min_size=1, max_size=7).map(" ".join),
                max_size=8).map("\n".join))
def test_ai_text_and_editor_lines(text):
    v = vorgabe.parse_text(text, M.Project().persons)     # Text-Editor: sammelt Fehler je Zeile
    for ln, msg in v.errors:
        assert isinstance(ln, int) and msg
    _apply_vorgabe(v)
    try:
        v = vorgabe.parse_vorgabe(text, M.Project())
    except ValueError:
        return
    _apply_vorgabe(v)


@FUZZ
@given(st.text(max_size=400))
def test_ai_random_text(text):
    try:
        v = vorgabe.parse_vorgabe(text, M.Project())
    except ValueError:
        return
    _apply_vorgabe(v)


def test_ai_deeply_nested_json():
    with pytest.raises(ValueError, match="verschachtelt"):
        vorgabe.parse_vorgabe("[" * 200_000 + "]" * 200_000)


# ---------------------------------------------------------------- Transkripte
@FUZZ
@given(st.one_of(st.text(max_size=300), any_json.map(json.dumps),
                 st.lists(st.sampled_from(TEXT_TOKENS + ["[SPEAKER_00]", "<v Sven>", "WEBVTT", "-->"]),
                          max_size=20).map(" ".join)),
       st.sampled_from(["", "json", "srt", "vtt", "txt"]))
def test_transcript_text(text, fmt):
    try:
        segs = transcript.parse_transcript_text(text, fmt)
    except ValueError:
        return
    transcript.to_srt(segs)
    transcript.segments_from_dicts(transcript.segments_to_dicts(segs))


@FUZZ
@given(st.binary(max_size=300), st.sampled_from(["t.srt", "t.json", "t.vtt", "t.txt"]))
def test_transcript_file(tmp_path_factory, raw, name):
    f = tmp_path_factory.mktemp("t") / name
    f.write_bytes(raw)
    try:
        transcript.load_transcript(f)
    except ValueError:
        pass


# ---------------------------------------------------------------- Vorlagen
@FUZZ
@given(st.one_of(any_json, st.dictionaries(st.sampled_from(list(presets.PRESET_FIELDS) + ["name"]), any_json)))
@example({"style_options": {"skala": math.inf}})
def test_preset_values(d):
    d2 = {"format": presets.PRESET_FORMAT, "version": 1, **d} if isinstance(d, dict) else d
    try:
        p = presets.apply_preset(M.Project(), d2) if isinstance(d2, dict) else presets.validate_preset(d2)
    except ValueError:
        return
    if isinstance(p, M.Project):
        _use_everywhere(_small(p))


@FUZZ
@given(st.binary(max_size=300))
def test_preset_and_prompt_files(tmp_path_factory, raw):
    d = tmp_path_factory.mktemp("v")
    (d / "a.vorlage.json").write_bytes(raw)
    (d / "a.prompt.json").write_bytes(raw)
    for fn, f in ((presets.load_preset, "a.vorlage.json"), (prompt_kit.load_template, "a.prompt.json")):
        try:
            fn(d / f)
        except ValueError:
            pass
    presets.default_preset(d)
    presets.list_presets(d)
    prompt_kit.list_templates(d)


@FUZZ
@given(any_json)
def test_prompt_template_from_dict(d):
    try:
        t = prompt_kit.PromptTemplate.from_dict(d)
    except ValueError:
        return
    prompt_kit.render(t, M.Project())


# ---------------------------------------------------------------- feste Grenzfälle
@pytest.mark.parametrize("field,value", [
    ("product_count", 10**9), ("product_count", 0), ("product_count", -3), ("product_count", "viele"),
    ("width", 0), ("width", -5), ("height", 10**6), ("fps", 0), ("fps", "nan"), ("fps", "inf"),
    ("table_seconds", -1), ("table_seconds", 1e300), ("product_count", True), ("width", [1]),
])
def test_bad_project_numbers_are_rejected_in_german(field, value):
    with pytest.raises(ValueError) as ei:
        M.Project.from_dict({field: value})
    msg = str(ei.value)
    assert "außerhalb" in msg or "Zahl" in msg, msg


@pytest.mark.parametrize("ev", [
    {"t": "inf", "kind": "test", "product": 1}, {"t": float("nan"), "kind": "ende"},
    {"t": 10**400, "kind": "ende"}, {"t": 1, "kind": "test", "product": 10**30},
    {"t": 1, "kind": "test", "product": 1.5}, {"t": 1, "kind": "punkte", "product": 1, "person": "A",
                                                "points": "nan"},
    {"t": [1], "kind": "ende"}, {"t": True, "kind": "ende"},
])
def test_bad_events_are_rejected(ev):
    with pytest.raises(ValueError, match="Ereignis Nr. 1"):
        M.Project.from_dict({"events": [ev]})


@pytest.mark.parametrize("label", ["{n.foo}", "{n[0]}", "{n:>99999999}", "{x}", "{", "{0}", "x" * 500])
def test_blind_label_never_breaks(label):
    p = M.Project(blind_label=label)
    out = p.product_label(3)
    assert 0 < len(out) <= 200
    render.render_frame(_small(p), 1.0)


def test_project_file_encodings(tmp_path):
    p = M.Project(title="Größter Test – äöü")
    p.events = [M.Event(1.0, "test", 1)]
    data = json.dumps(p.to_dict(), ensure_ascii=False)
    for enc in ("utf-8", "utf-8-sig", "utf-16", "utf-32"):
        f = tmp_path / f"{enc}.punkte.json"
        f.write_bytes(data.encode(enc))
        assert M.load_project(f).title == "Größter Test – äöü", enc
    f = tmp_path / "ansi.punkte.json"
    f.write_bytes(data.encode("cp1252"))
    with pytest.raises(ValueError, match="UTF-8"):
        M.load_project(f)
    for raw, match in ((b"", "leer"), (b"\x00\x01\x02binary", "Binär"), (b"   \n", "leer")):
        f.write_bytes(raw)
        with pytest.raises(ValueError, match=match):
            M.load_project(f)


def test_csv_utf16_from_excel(tmp_path):
    f = tmp_path / "w.csv"
    f.write_bytes("zeit\ttyp\tprodukt\tperson\tpunkte\n1\ttest\t1\t\t\n2\tpunkte\t1\tA\t7,5\n".encode("utf-16"))
    ev = M.import_csv(f)
    assert [e.kind for e in ev] == ["test", "punkte"] and ev[1].points == 7.5


def test_csv_rejects_absurd_values(tmp_path):
    f = tmp_path / "w.csv"
    for row, match in (("inf;test;1", "Zeit"), ("1;test;99999", "zu groß"), ("1;test;²", "ganze Zahl")):
        f.write_text("zeit;typ;produkt\n" + row + "\n", encoding="utf-8")
        with pytest.raises(ValueError, match=match):
            M.import_csv(f)


def test_video_path_with_null_byte_is_harmless():
    p = M.Project(video="a\x00b.mp4")
    M.check(p)
