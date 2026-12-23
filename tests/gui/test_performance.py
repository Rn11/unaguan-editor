"""Schneller, aber gleiches Ergebnis: gleichzeitiges Schneiden, gemerkte Notizzeilen, Fenster vor der Sitzung."""
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from cs2clipper.core import cutting
from cs2clipper.gui import backend as b
from cs2clipper.gui import session
from cs2clipper.gui.main_window import MainWindow
from cs2clipper.gui.worker import CUT_THREADS, CutWorker


def _jobs(names):
    group = SimpleNamespace(name="cs2_001")
    return [SimpleNamespace(group=group, clip=SimpleNamespace(start=i, end=i + 1, comment=""), duration=1.0,
                            output=Path(n)) for i, n in enumerate(names)]


def _run(jobs, run_job, monkeypatch, on_done=None):
    monkeypatch.setattr(b, "run_job", run_job)
    w = CutWorker(jobs, b.CutOptions())
    done, counts = [], []
    w.jobDone.connect(lambda st, msg, job: (done.append((st, msg)), on_done and on_done(w)))
    w.finished.connect(counts.append)
    w.run()
    return done, counts[0]


class _Busy:
    """Zählt, wie viele Aufträge höchstens gleichzeitig liefen."""

    def __init__(self):
        self.lock, self.now, self.most = threading.Lock(), 0, 0

    def __enter__(self):
        with self.lock:
            self.now += 1
            self.most = max(self.most, self.now)

    def __exit__(self, *_exc):
        with self.lock:
            self.now -= 1


def test_clips_are_cut_in_parallel_and_reported_in_order(qtbot, monkeypatch):
    busy = _Busy()

    def run_job(job, _opts, _cancel):
        with busy:
            time.sleep(0.09 if job.clip.start % 2 == 0 else 0.03)
        return "neu", job.output.name

    done, counts = _run(_jobs([f"c{i}.mkv" for i in range(6)]), run_job, monkeypatch)
    assert busy.most == CUT_THREADS
    assert [m for _s, m in done] == [f"c{i}.mkv" for i in range(6)]
    assert counts["neu"] == 6


def test_same_output_is_never_written_twice_at_once(qtbot, monkeypatch):
    busy = _Busy()

    def run_job(job, _opts, _cancel):
        with busy:
            time.sleep(0.03)
        return "neu", ""

    _done, counts = _run(_jobs(["c.mkv", "c.mp4", "c.mkv"]), run_job, monkeypatch)
    assert busy.most == 1 and counts["neu"] == 3


def test_cancel_and_unexpected_error_stop_the_rest(qtbot, monkeypatch):
    def run_job(job, _opts, cancel):
        return ("abgebrochen", "abgebrochen") if cancel.wait(0.05) else ("neu", "")

    done, counts = _run(_jobs([f"c{i}.mkv" for i in range(20)]), run_job, monkeypatch, lambda w: w.cancel())
    assert counts["neu"] + counts["abgebrochen"] == 20 and counts["neu"] <= 2 * CUT_THREADS

    started = []

    def broken(job, _opts, _cancel):
        started.append(job)
        raise RuntimeError("kaputt")

    done, counts = _run(_jobs([f"c{i}.mkv" for i in range(20)]), broken, monkeypatch)
    assert counts["fehler"] == 1 and "kaputt" in done[-1][1]
    assert len(started) <= CUT_THREADS


def test_only_one_encoder_at_a_time():
    busy = _Busy()

    def encode():
        with cutting._encode_turn(None), busy:
            time.sleep(0.03)

    threads = [threading.Thread(target=encode) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert busy.most == 1
    # ein abgebrochener Clip wartet nicht auf den laufenden Encoder und gibt dessen Sperre nicht frei
    cancel = threading.Event()
    cancel.set()
    with cutting._encode_turn(None):
        with cutting._encode_turn(cancel):
            pass
        assert cutting._encode_lock.locked()


def test_plan_lists_existing_clips_too(tmp_path):
    doc = b.parse_text("cs2_001:\n0:01\t0:03\teins\n0:05\t0:07\tzwei chat\n0:50\t0:55\tzu spät\n")
    opts = b.CutOptions(zooms=b.zoom.ZoomBook())
    a = b.Assignment(tmp_path / "cs2_001.mkv", b.MediaInfo(tmp_path / "cs2_001.mkv", 12.0), [], doc.groups[0])
    first = b.plan_cuts([a], opts)
    first.jobs[0].output.parent.mkdir(parents=True)
    first.jobs[0].output.touch()
    now = b.plan_cuts([a], opts)
    everything = b.plan_cuts([a], b.CutOptions(**{**opts.__dict__, "overwrite": True}))
    assert [j.clip.comment for j in now.jobs] == ["zwei chat"]
    assert now.all_jobs == everything.jobs and len(now.all_jobs) == 2


def test_rereading_gives_independent_clips():
    text = "cs2_001:\n0:01\t0:03\teins\n0:09\t0:06\tverdreht\n12:75\t13:10\tkaputt\n0:20\t0:25\tab 0:40\n"
    one, two = b.parse_text(text), b.parse_text(text)
    assert one == two
    one.groups[0].clips[0].warnings.append("x")
    assert not two.groups[0].clips[0].warnings and not b.parse_text(text).groups[0].clips[0].warnings


def test_window_is_shown_before_the_session_is_loaded(qtbot, tmp_path, monkeypatch):
    notes = tmp_path / "notizen.txt"
    notes.write_text("cs2_001:\n0:01\t0:03\teins\n", encoding="utf-8")
    session.save(session.Session(videos=[], notes=[str(notes)], free_text="", out_dir="", options={}, manual={},
                                 geometry="", tab=1, parsed=True))
    w = MainWindow()
    qtbot.addWidget(w)
    visible = []
    orig = w.parse_and_assign
    monkeypatch.setattr(w, "parse_and_assign", lambda: (visible.append(w.isVisible()), orig()))
    w.show_and_restore()
    assert visible == [True]
    assert w.clip_table.rowCount() == 1 and w.tabs.currentIndex() == 1
