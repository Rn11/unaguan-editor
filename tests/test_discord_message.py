import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "discord_message", Path(__file__).resolve().parent.parent / "scripts" / "discord_message.py")
dm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dm)

ROOT = Path(__file__).resolve().parent.parent


def _build(text, v="1.0.0"):
    return dm.build(text, v, "CS2 Clipper", "https://dl/x.exe", "https://rel/v1")


def test_short_section_complete_with_links():
    msg = _build("## 1.0.0\n\n**Neu**\n- Knopf A: macht B.\n  Geht über Menü C.\n")
    assert "CS2 Clipper 1.0.0 ist da" in msg
    assert "- Knopf A: macht B. Geht über Menü C." in msg  # umbrochene Zeile zusammengefügt
    assert "https://dl/x.exe" in msg and "<https://rel/v1>" in msg


def test_long_section_shortened_to_first_sentences():
    items = "\n".join(f"- Punkt {i} ist neu. " + "Lange Erklärung dazu. " * 8 for i in range(12))
    msg = _build(f"## 1.0.0\n\n**Neu**\n{items}\n")
    assert len(msg) <= dm.LIMIT
    assert "- Punkt 11 ist neu." in msg and "Lange Erklärung" not in msg


def test_very_long_section_drops_items_and_points_to_notes():
    items = "\n".join(f"- Punkt {i} " + "x" * 300 + "." for i in range(30))
    msg = _build(f"## 1.0.0\n\n**Neu**\n{items}\n\n**Geändert**\n- y\n")
    assert len(msg) <= dm.LIMIT
    assert "Punkt 0" in msg and "siehe Release Notes" in msg
    assert not msg.split("… und mehr")[0].rstrip().endswith("**Neu**")


def test_code_not_split():
    assert dm.first_sentence("- Datei `a. B` liegt hier. Rest.") == "- Datei `a. B` liegt hier."


def test_missing_section():
    assert "Kleinere Verbesserungen" in _build("## 0.1.0\n\nalt\n")


def test_real_changelogs_fit():
    for cl in (ROOT / "CHANGELOG.md", ROOT / "discowars" / "CHANGELOG.md"):
        text = cl.read_text(encoding="utf-8")
        for v in dm.re.findall(r"^## (\d[\w.\-]*)\s*$", text, dm.re.M):
            assert len(_build(text, v)) <= dm.LIMIT


def test_abbreviations_and_bold_continuation_lines():
    """„z. B.“ beendet keinen Satz, und eine umbrochene Zeile, die mit **fett** beginnt, gehört zum Punkt."""
    cl = ("## 1.0.0\n\n**Neu**\n- **A:** Vorlagen (z. B. Gelb, Grün) zur Auswahl. Zweiter Satz.\n"
          "- **B:** Im Tab X auswählen oder per Rechtsklick\n  **Nur diesen Clip …** wählen. Noch was.\n")
    blocks = dm.blocks(dm.section("1.0.0", cl))
    assert blocks == ["**Neu**", "- **A:** Vorlagen (z. B. Gelb, Grün) zur Auswahl. Zweiter Satz.",
                      "- **B:** Im Tab X auswählen oder per Rechtsklick **Nur diesen Clip …** wählen. Noch was."]
    assert dm.first_sentence(blocks[1]) == "- **A:** Vorlagen (z. B. Gelb, Grün) zur Auswahl."
