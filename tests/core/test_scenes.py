"""Autopilot: Szenen ohne Notizen finden, mit den Notizen zusammenführen, Eingriffe einzeln umschalten."""
import copy
from dataclasses import replace
from pathlib import Path

import pytest

from cs2clipper.core import cutting, episode, notes, scenes, zoom
from cs2clipper.core.autopilot_signals import CHAT, KILL, LAUT, Analysis, Event
from cs2clipper.core.episode import CLIP, Episode, Material, Settings
from cs2clipper.core.scenes import GUESS, LIKELY, SURE


def analysis(*events, duration=600.0, voice=None):
    return Analysis(duration, sorted(events, key=lambda e: e.time), voice or [-50.0] * int(duration * 10))


def kill(t):
    return Event(t, KILL)


def loud(t, db=9.0):
    return Event(t, LAUT, db, t + 1)


# --------------------------------------------------------------------------- Finden und bewerten


def test_scores_and_confidence():
    one, _ = scenes.rate([kill(1)])
    two, why = scenes.rate([kill(1), kill(3)])
    ace, _ = scenes.rate([kill(t) for t in range(5)])
    react, why_react = scenes.rate([kill(1), loud(2)])
    assert 0 < one < two < ace <= 100 and one < react
    assert why == ["2 eigene Kills/Assists"] and "Reaktion auf Kill" in why_react
    assert scenes.rate([Event(1, CHAT)] * 50)[0] < scenes.MIN_SCORE     # Chat allein macht keine Szene
    assert scenes.rate([])[0] == 0
    found = scenes.find(analysis(kill(50), kill(54), kill(56), kill(150), loud(151), *[loud(t, 30) for t in (250, 253, 256)]))
    assert [(s.comment, s.sure) for s in found] == [("Dreierkill", SURE), ("Kill", LIKELY), ("Reaktion", GUESS)]


def test_groups_limits_and_pauses():
    s = scenes.find(analysis(kill(100), kill(105), loud(106), kill(300), loud(301)))
    assert [x.comment for x in s] == ["Doppelkill", "Kill"]
    assert s[0].start <= 96 and s[0].end >= 107 and s[0].end - s[0].start <= scenes.MAX_LENGTH
    many = scenes.find(analysis(*[kill(t) for t in range(50, 250, 5)]))     # dauernd etwas los
    assert len(many) > 5 and all(x.end - x.start <= scenes.MAX_LENGTH for x in many)
    assert all(a.end <= b.start for a, b in zip(many, many[1:]))
    assert scenes.find(analysis()) == []
    edge = scenes.find(analysis(kill(0.6), kill(1.6), kill(598.5), kill(599.5)))
    assert edge[0].start == 0 and edge[-1].end <= 600
    voice = [-20.0] * 6000
    voice[915:935] = [-60.0] * 20       # Pause um 92,5 s
    voice[1130:1150] = [-60.0] * 20     # Pause um 114 s
    s = scenes.find(analysis(kill(100), kill(108), voice=voice))[0]
    assert s.start in (92, 93) and s.end in (113, 114, 115)


def test_notes_win_over_found_scenes():
    g = notes.parse_text("cs2_001:\n1:35\t1:48\tlustig\nx[3:15\t3:30]\tnix\n").groups[0]
    a = analysis(kill(100), kill(104), kill(200), kill(203), kill(300), kill(303))
    s = scenes.find(a, g)
    assert len(s) == 1 and s[0].start > 290             # notiert und aussortiert kommt nicht noch einmal
    # ein Clip mitten in einer langen Folge: daneben bleibt übrig, ohne Überschneidung
    g = notes.parse_text("cs2_001:\n1:38\t1:44\tx\n").groups[0]
    s = scenes.find(analysis(*[kill(t) for t in (92, 95, 100, 106, 109)]), g)
    assert len(s) == 2 and s[0].end <= 98 and s[1].start >= 104


def test_cache(tmp_path):
    areas = {a.key: a for a in zoom.DEFAULT_AREAS}
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    name = scenes.cache_name(video, areas["killfeed"], areas["chat"])
    assert scenes.load(name) is None
    a = analysis(kill(100), loud(104))
    assert scenes.save(name, a) and scenes.load(name) == a
    video.write_bytes(b"xy")            # andere Aufnahme unter gleichem Namen
    assert scenes.cache_name(video, areas["killfeed"], areas["chat"]) != name
    scenes.state.write_json(name, {"duration": 1, "events": [[1]]})
    assert scenes.load(name) is None


# --------------------------------------------------------------------------- In der Folge


def material(text: str = "", events: dict | None = None, env=None) -> list[Material]:
    """Clips aus ``text`` und gefundene Szenen. ``events``: Aufnahme -> Ereignisse."""
    out, groups = [], {}
    opts = cutting.CutOptions(buffer=1.5, overwrite=True, zooms=zoom.ZoomBook())
    areas = list(zoom.DEFAULT_AREAS)
    for g in notes.parse_text(text).groups if text else []:
        groups[g.name] = g
        for j in cutting.plan_group(g, Path(f"/v/{g.name}.mkv"), opts).jobs:
            out.append(Material(j, 600, 1, events=(events or {}).get(g.name, []), areas=areas))
    for name, ev in (events or {}).items():
        for s in scenes.find(analysis(*ev), groups.get(name)):
            out.append(Material(episode.found_job(s, Path(f"/v/{name}.mkv"), 600, groups.get(name)), 600, 1, events=ev, areas=areas))
    for m in out:
        m.env = env(m) if env else []
    return out


PLAIN = Settings(title="", opener=False, cards=False)


def clips(ep: Episode) -> list:
    return [(Path(s.source).stem, s.label) for s in ep.shots if s.kind == CLIP]


def test_episode_without_any_notes():
    m = material(events={"cs2_010": [kill(50), kill(54)], "cs2_9": [kill(100), loud(101), *[loud(t, 30) for t in (300, 303)]]})
    ep = episode.plan(m, PLAIN)
    assert clips(ep) == [("cs2_9", "Kill"), ("cs2_010", "Doppelkill")]           # nach Dateiname, Zahlen als Zahlen
    first = ep.shots[1]
    assert first.found and first.sure == LIKELY and first.why[0].text.startswith("Ohne Notiz gefunden: 2 eigene Kills")
    assert first.zooms[0].label == "Killfeed" and 54 <= first.zooms[0].start < 55
    assert len(ep.unused) == 1 and "unsicher (laut" in ep.unused[0].reason
    assert len(clips(episode.plan(m, replace(PLAIN, found="alle")))) == 3
    assert not any(s.zooms for s in episode.plan(m, replace(PLAIN, auto_zooms=False)).shots)


def test_found_scenes_and_notes_on_one_timeline():
    text = "cs2_003:\n0:30\t0:40\tnotiert\n5:00\t5:10\tspäter\ncs2_001:\n0:10\t0:20\teins\n"
    m = material(text, {"cs2_003": [kill(100), kill(103), kill(305)], "cs2_002": [kill(100), kill(103)]})
    ep = episode.plan(m, PLAIN)
    # zeitlich zwischen die Clips derselben Aufnahme; Aufnahme ohne Notizen nach dem Namen einsortiert
    assert clips(ep) == [("cs2_002", "Doppelkill"), ("cs2_003", "notiert"), ("cs2_003", "Doppelkill"), ("cs2_003", "später"),
                         ("cs2_001", "eins")]
    late = ep.shots[3]
    assert not late.found and [z.label for z in late.zooms] == ["Killfeed"]     # auch notierte Clips bekommen den Zoom
    # bei knapper Ziellänge bleiben die Notizen
    short = episode.plan(m, replace(PLAIN, minutes=(15 + 32) / 60))
    assert [x for _v, x in clips(short)] == ["notiert", "später", "eins"]
    # auch wenn eine lange gefundene Szene besser in die Länge passte als zwei kurze Clips
    m = material("cs2_001:\n0:10\t0:25\ta\n0:30\t0:45\tb\n", {"cs2_001": [kill(t) for t in (100, 106, 112)]})
    short = episode.plan(m, replace(PLAIN, minutes=(15 + 32) / 60))
    assert [x for _v, x in clips(short)] == ["a", "b"]


def test_kills_are_never_cut_away():
    # nur am Anfang laut, danach still, aber mit eigenem Kill mitten in der Stille
    def env(m):
        return [-15.0 if i < 60 else -55.0 for i in range(round(m.job.duration / episode.STEP))]
    text = "cs2_001:\n0:30\t1:00\tx\n"
    ep = episode.plan(material(text, {"cs2_001": [kill(48), kill(58)]}, env), PLAIN)
    shots = [s for s in ep.shots if s.kind == CLIP]
    for t in (48, 58):
        assert any(s.start <= t - 1.5 and t + 1.5 <= s.end and s.speed == 1 for s in shots), t
    # ungefähre Zeiten werden aufs Geschehen eingegrenzt
    ep = episode.plan(material("cs2_001:\n1:20~\t2:20~\tgrob\n", {"cs2_001": [kill(100), kill(104)]}), PLAIN)
    s = ep.shots[0]
    assert 85 <= s.start <= 95 and 105 <= s.end <= 112 and [r.what for r in s.why[:2]] == [episode.FROM, episode.TO]
    assert ep.toggle(s.uid, 0) and s.start == 80 and ep.toggle(s.uid, 0) and s.start > 85


# --------------------------------------------------------------------------- Eingriffe umschalten


def test_guesses_are_off_and_can_be_switched_on():
    text = "cs2_001:\n0:30\t0:40\ttraurig kobe\n1:00\t1:10\ts/w\n"
    ep = episode.plan(material(text), PLAIN)
    s, bw = ep.shots[:2]
    kobe = next(i for i, r in enumerate(s.why) if r.what == episode.TEXT)
    gray = next(i for i, r in enumerate(s.why) if r.what == episode.GRAY)
    assert not s.texts and not s.gray and s.why[kobe].sure == GUESS and s.sure == "" and bw.gray and bw.sure == SURE
    assert ep.toggle(s.uid, kobe) and s.texts[0].text == "KOBE" and ep.toggle(s.uid, gray) and s.gray and s.sure == GUESS
    s.texts[0].text = "KOBE!"                               # von Hand geändert: Aus- und Anschalten behält das
    assert ep.toggle(s.uid, kobe) and not s.texts and ep.toggle(s.uid, kobe) and s.texts[0].text == "KOBE!"
    assert Episode.from_json(ep.to_json()).to_json() == ep.to_json()
    assert not ep.toggle(s.uid, 99) and not ep.toggle("weg", 0)
    s = episode.plan(material(text), replace(PLAIN, guesses=True)).shots[0]
    assert s.texts and s.gray


def test_pauses_off_and_on_again():
    def env(m):
        return [-15.0 if i < 65 or i > 165 else -55.0 for i in range(round(m.job.duration / episode.STEP))]
    m = material('cs2_001:\n0:30\t1:00\t"hallo" s/w chat\n', env=env)
    ep = episode.plan(m, PLAIN)
    before = copy.deepcopy(ep)
    assert [s.speed for s in ep.shots if s.kind == CLIP] in ([1, 1], [1, episode.FAST, 1])
    first = ep.shots[0]
    nr = next(i for i, r in enumerate(first.why) if r.what == episode.PAUSES)
    assert all(s.gray and any(r.what == episode.GRAY for r in s.why) for s in ep.shots if s.kind == CLIP)
    assert ep.toggle(first.uid, nr)
    whole = ep.shots[0]
    assert len([s for s in ep.shots if s.kind == CLIP]) == 1 and whole.end == before.shots[-2].end
    assert [t.text for t in whole.texts] == ["hallo"] and len(whole.zooms) == 1
    assert len({(r.what, r.tag) for r in whole.why}) == len(whole.why)
    nr = next(i for i, r in enumerate(whole.why) if r.what == episode.PAUSES)
    assert not whole.active(whole.why[nr]) and ep.toggle(whole.uid, nr)
    assert [(s.start, s.end, s.speed, s.gray, len(s.texts), len(s.zooms)) for s in ep.shots] == \
        [(s.start, s.end, s.speed, s.gray, len(s.texts), len(s.zooms)) for s in before.shots]
    # die Fortsetzung wurde verschoben: nichts zusammenkleben, was nicht mehr zusammengehört
    ep.move(ep.shots[0].uid, len(ep.shots))
    assert not ep.toggle(first.uid, next(i for i, r in enumerate(ep.shots[-1].why) if r.what == episode.PAUSES))


def test_split_shares_the_reasons():
    ep = episode.plan(material('cs2_001:\n0:30\t0:50\tkillfeed "oha"\n', {"cs2_001": [kill(45)]}), PLAIN)
    s = ep.shots[0]
    s.zooms[0].start = 45
    b = ep.shots[ep.index(ep.split(s.uid, 10))]
    assert [r.what for r in s.why if r.what] == [episode.TEXT] and [r.what for r in b.why if r.what] == [episode.ZOOM]
    assert not s.zooms and b.zooms and s.texts and not b.texts


def test_new_scenes_do_not_repeat_what_is_there():
    ev = {"cs2_001": [kill(100), kill(103), kill(300), kill(303)]}
    ep = episode.plan(material(events=ev), PLAIN)
    ep.shots[0].ref = "auto|cs2_001|90|107"                 # mit etwas anderen Grenzen gefunden
    ep.remove(ep.shots[1].uid)
    assert episode.new_material(ep, material(events=ev), PLAIN) == 0
    ev["cs2_001"] += [kill(500), kill(503)]
    assert episode.new_material(ep, material(events=ev), PLAIN) == 1 and ep.unused[0].reason == "ohne Notiz gefunden"


@pytest.mark.parametrize("reason", [{"text": "x", "what": "anfang", "data": [1]}, {"text": "x", "what": "zoom", "data": [{}]},
                                    {"text": "x", "what": "ton", "data": ["a"]}, {"text": 5}, {"weg": 1}, 3,
                                    {"text": "x", "what": "stille", "data": [[1, 2]]}])
def test_broken_reasons_are_refused(reason):
    ep = Episode([episode.card("x", 1)]).to_json()
    ep["shots"][0]["why"] = [reason]
    with pytest.raises(ValueError):
        Episode.from_json(ep)


