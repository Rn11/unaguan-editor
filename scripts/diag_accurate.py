"""Temporärer Diagnoselauf (wird vor dem Merge entfernt): welche ffmpeg-Variante hängt?"""
import glob, os, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests" / "core"))
import avmeasure as av

real = glob.glob(r"C:\ProgramData\chocolatey\lib\ffmpeg\tools\**\bin\ffmpeg.exe", recursive=True)
FF = real[0] if real else "ffmpeg"
FP = FF.replace("ffmpeg.exe", "ffprobe.exe") if real else "ffprobe"
print("ffmpeg:", FF, flush=True)
d = Path("diag"); d.mkdir(exist_ok=True)
src = d / "src.mkv"
av.make_source(FF, src, seconds=20, fps=30, gop=250, audio_tracks=3)
src1 = d / "src1.mp4"
av.make_source(FF, src1, seconds=20, fps=30, gop=60, audio_tracks=1)
base = [FF, "-hide_banner", "-nostdin", "-loglevel", "error", "-y"]
enc = ["-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac"]
def V(s, a, b, seek=9, copyts=True, vf=True, af=True, t=True, extra=()):
    c = base + (["-ss", str(seek)] if seek is not None else []) + (["-copyts"] if copyts else []) + ["-i", str(s), "-map", "0:v:0", "-map", "0:a?"]
    if vf: c += ["-vf", f"trim=start={a}:end={b},setpts=PTS-STARTPTS"]
    if af: c += ["-af", f"atrim=start={a}:end={b},asetpts=PTS-STARTPTS"]
    c += list(extra) + enc + (["-t", str(b - a)] if t else [])
    return c
variants = {
    "precise": V(src, 10, 15),
    "precise_no_t": V(src, 10, 15, t=False),
    "precise_1track_mp4": V(src1, 10, 15),
    "copyts_vf_only": V(src, 10, 15, af=False),
    "copyts_af_only": V(src, 10, 15, vf=False),
    "copyts_nofilter": V(src, 10, 15, vf=False, af=False),
    "trim_noseek": V(src, 10, 15, seek=None),
    "classic": base + ["-ss", "10", "-i", str(src), "-t", "5", "-map", "0:v:0", "-map", "0:a?"] + enc,
    "filter_complex": base + ["-ss", "9", "-copyts", "-i", str(src), "-filter_complex",
        "[0:v:0]trim=start=10:end=15,setpts=PTS-STARTPTS[v];[0:a:0]atrim=start=10:end=15,asetpts=PTS-STARTPTS[a0];"
        "[0:a:1]atrim=start=10:end=15,asetpts=PTS-STARTPTS[a1];[0:a:2]atrim=start=10:end=15,asetpts=PTS-STARTPTS[a2]",
        "-map", "[v]", "-map", "[a0]", "-map", "[a1]", "-map", "[a2]"] + enc,
}
for name, cmd in variants.items():
    out = d / f"{name}.mp4"
    t0 = time.time()
    p = subprocess.Popen(cmd + [str(out)], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        o, _ = p.communicate(timeout=60)
        res = f"rc={p.returncode} {time.time()-t0:.1f}s {o.decode(errors='replace')[-300:]!r}"
        if p.returncode == 0:
            fps = 30
            m = av.measure(FF, FP, out, fps)
            res += f" start={m.first_src:.3f} end={m.last_src+1/fps:.3f} sync={m.sync_ms} tracks={m.audio_tracks}"
    except subprocess.TimeoutExpired:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
        res = "HAENGT (>60 s)"
    print(f"{name:20} {res}", flush=True)
