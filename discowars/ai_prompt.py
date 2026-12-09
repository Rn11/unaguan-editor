"""KI-Brücke: Auftrag (Prompt) für ein beliebiges Chat-KI-Tool bauen und dessen Antwort einlesen.

Die KI liefert nur eine *Vorgabe* (Ereignisliste + Projektangaben) als JSON, XML oder
Text; das Programm rendert die Overlays selbst. Keine Netzwerkzugriffe, keine API-Keys.

- :func:`build_prompt` – deutscher Auftrag: Quelle Transkript oder Video, eigener Kontext,
  Antwortformat, optional die bisherige Liste zum Prüfen/Ergänzen
- :func:`parse_ai_reply` – Antwort -> ``list[Event]`` (Details: :func:`vorgabe.parse_vorgabe`)
"""
from __future__ import annotations

from collections.abc import Iterable

from .model import Event, Project
from .vorgabe import parse_vorgabe

from .prompt_kit import FORMATS, SOURCES, PromptTemplate, render  # noqa: E402,F401


def build_prompt(project: Project, segments: Iterable | None = None, *, source: str = "transkript",
                 context: str = "", answer_format: str = "json", include_events: bool = False,
                 template: PromptTemplate | None = None, with_transcript: bool | None = None) -> str:
    """Deutscher Auftrag für ein Chat-KI-Tool (ChatGPT, Claude, Gemini …), gebaut aus den Bausteinen
    des Prompt-Baukastens (:mod:`discowars.prompt_kit`, Standard: Universalprompt).

    ``segments``: Transkript-Segmente (``start``, ``text``, optional ``speaker``).
    ``source``: ``"transkript"`` (KI liest das Transkript) oder ``"video"`` (KI sieht das Video selbst;
    ein vorhandenes Transkript wird als Hilfe mitgeschickt). ``context``: freier Text vom Nutzer.
    ``answer_format``: ``json`` | ``xml`` | ``text``. ``include_events``: bisherige Liste prüfen lassen.
    """
    return render(template or PromptTemplate.universal(), project, segments, source=source,
                  answer_format=answer_format, context=context, include_events=include_events,
                  with_transcript=with_transcript)


def parse_ai_reply(text: str, project: Project | None = None) -> list[Event]:
    """Liest die Antwort eines Chat-KI-Tools und liefert die Ereignisse (nach Zeit sortiert).

    Versteht JSON, XML und das Text-Format (siehe :mod:`discowars.vorgabe`), ```-Blöcke, Text
    drumherum, Zeiten als ``"m:ss"``/``"m:ss,cc"`` oder Sekunden, deutsche Typnamen, Personennamen
    statt Schlüssel (mit ``project``) und unbekannte Felder. Fehler -> ``ValueError`` (deutsch).
    """
    return parse_vorgabe(text, project).events
