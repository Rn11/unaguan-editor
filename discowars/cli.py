"""Kommandozeile: ``python -m discowars <befehl> ...``

  render  <projekt.punkte.json|wertungen.csv> --frame <sek> out.png [--stil ID] [--hintergrund]
  paket   <projekt> <ordner> [--stil ID] [--von s --bis s]
  vorschau <projekt> out.mp4 [--video v.mp4] [--von s --bis s] [--stil ID]
  csv2json wertungen.csv projekt.punkte.json [--personen A=Sven,B=Lars] [--titel T] [--stil ID]
  pruefen <projekt>
  stile
"""
from __future__ import annotations

import argparse
import sys
import time

from . import render as R
from .model import Person, check, load_any, project_from_csv, save_project


def _project(path, stil=None):
    p = load_any(path)
    if stil:
        p.style = stil
    return p


def _progress():
    last = [0.0]

    def cb(done, total, text):
        now = time.monotonic()
        if now - last[0] > 1.0 or done >= total:
            last[0] = now
            pct = 100 * done / total if total else 100
            print(f"\r{pct:5.1f}%  {text:<40}", end="", flush=True)
    return cb


def _persons(spec: str) -> list[Person]:
    out = []
    for part in spec.split(","):
        if not part.strip():
            continue
        k, _, name = part.partition("=")
        out.append(Person(k.strip(), (name or k).strip()))
    if len(out) < 2:
        raise argparse.ArgumentTypeError("mindestens zwei Personen, z. B. A=Sven,B=Lars")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m discowars", description="Punktetabelle-Overlays rendern")
    sub = ap.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("render", help="ein Bild rendern")
    a.add_argument("projekt")
    a.add_argument("out")
    a.add_argument("--frame", type=float, required=True, help="Zeitpunkt in Sekunden")
    a.add_argument("--stil")
    a.add_argument("--hintergrund", action="store_true", help="graublauer statt transparenter Hintergrund")

    a = sub.add_parser("paket", help="Overlay-Paket für VEGAS schreiben")
    a.add_argument("projekt")
    a.add_argument("ordner")
    a.add_argument("--stil")
    a.add_argument("--von", type=float)
    a.add_argument("--bis", type=float)

    a = sub.add_parser("vorschau", help="Kontrollvideo (MP4)")
    a.add_argument("projekt")
    a.add_argument("out")
    a.add_argument("--video")
    a.add_argument("--von", type=float, default=0.0)
    a.add_argument("--bis", type=float)
    a.add_argument("--stil")

    a = sub.add_parser("csv2json", help="wertungen.csv in ein Projekt umwandeln")
    a.add_argument("csv")
    a.add_argument("json")
    a.add_argument("--personen", type=_persons, help="z. B. A=Sven,B=Lars")
    a.add_argument("--titel")
    a.add_argument("--stil")

    a = sub.add_parser("pruefen", help="Projekt prüfen (Warnungen)")
    a.add_argument("projekt")

    sub.add_parser("stile", help="verfügbare Stile auflisten")

    args = ap.parse_args(argv)
    if args.cmd == "stile":
        for sid, name in R.list_styles():
            opts = ", ".join(o["key"] for o in R.style_options_schema(sid))
            print(f"{sid:<14} {name:<22} Optionen: {opts}")
        return 0
    if args.cmd == "csv2json":
        p = project_from_csv(args.csv)
        if args.personen:
            p.persons = args.personen
        if args.titel:
            p.title = args.titel
        if args.stil:
            p.style = args.stil
        save_project(p, args.json)
        print(f"{len(p.events)} Ereignisse -> {args.json}")
        for w in check(p):
            print("Hinweis:", w)
        return 0
    if args.cmd == "pruefen":
        ws = check(_project(args.projekt))
        for w in ws:
            print(w)
        if not ws:
            print("Keine Auffälligkeiten.")
        return 1 if ws else 0
    p = _project(args.projekt, args.stil)
    if args.cmd == "render":
        img = R.render_frame(p, args.frame)
        if args.hintergrund:
            from PIL import Image
            bg = Image.new("RGBA", img.size, (90, 110, 130, 255))
            bg.alpha_composite(img)
            img = bg.convert("RGB")
        img.save(args.out)
        print(args.out)
        return 0
    from .package import export_package, export_preview_video
    if args.cmd == "paket":
        t0 = time.monotonic()
        out = export_package(p, args.ordner, progress=_progress(), start=args.von, end=args.bis)
        print(f"\n{out}  ({time.monotonic() - t0:.0f} s)")
        return 0
    if args.cmd == "vorschau":
        out = export_preview_video(p, args.out, video=args.video, start=args.von, end=args.bis, progress=_progress())
        print(f"\n{out}")
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
