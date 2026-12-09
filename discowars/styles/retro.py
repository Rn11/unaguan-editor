"""Stile 6-10 aus dem Prototyp (stile2.py): Kassenbon, Regaletikett, LED-Anzeige, Kreidetafel, Pop-Art."""
from __future__ import annotations

import functools
import math
import random

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from .common import Ctx, back, composite, ease, fade, font, format_points, ft, mix, person_colors


def _pts(v, dash="-"):
    return dash if v is None else format_points(v)


# ------------------------------------------------------------ 6 Kassenbon
@functools.lru_cache(maxsize=4)
def _papier(h: int) -> Image.Image:
    rnd = random.Random(3)
    h = max(900, h)
    papier = Image.new("RGBA", (460, h), (248, 246, 240, 255))
    pd = ImageDraw.Draw(papier)
    for _ in range(9000 * h // 900):
        x, y = rnd.randrange(460), rnd.randrange(h)
        g = rnd.randrange(225, 248)
        pd.point((x, y), fill=(g, g, g - 4, 255))
    return papier


def kassenbon(img, ctx: Ctx, t, alpha):
    Z = ctx.tl.zeilen(t)
    if not Z:
        return
    P = ctx.persons
    mono, monob = ft("CourierPrime-Regular.ttf", 22), ft("CourierPrime-Bold.ttf", 24)
    ink = (38, 38, 44)
    RH = 40
    H = 200 + len(Z) * RH + 150
    L = _papier(H).crop((0, 0, 460, H))
    d = ImageDraw.Draw(L)
    zz = [(0, H - 14)] + [(x, H - (14 if (x // 12) % 2 == 0 else 0)) for x in range(0, 461, 12)] + [(460, H - 14)]
    mask = Image.new("L", L.size, 255)
    ImageDraw.Draw(mask).polygon([(0, H)] + zz + [(460, H)], fill=0)
    d.text((230, 34), str(ctx.opt("ueberschrift", "DISCOUNTER-CHECK")), font=ft("CourierPrime-Bold.ttf", 30), fill=ink,
           anchor="mm")
    d.text((230, 66), str(ctx.opt("unterzeile", "Filiale: Wohnzimmer  *  Kasse 1")), font=mono, fill=ink, anchor="mm")
    # Bon-Nr. hängt am letzten Ereignis (nicht an jedem Bild) -> ruhige Strecken bleiben Standbilder
    last = max([x for x in ctx.tl.times if x <= t], default=0.0)
    d.text((230, 92), f"Bon-Nr. {int(last * 10):05d}", font=mono, fill=ink, anchor="mm")
    d.text((24, 132), "POS  ARTIKEL", font=mono, fill=ink, anchor="lm")
    initials = "+".join((ctx.names[w] or "?")[0] for w in P)
    d.text((436, 132), f"{initials}  PKT", font=mono, fill=ink, anchor="rm")
    d.text((230, 156), "-" * 34, font=mono, fill=ink, anchor="mm")
    for z in Z:
        y = 182 + z["yi"] * RH
        name = z["name"].upper()
        dots = "." * max(2, 14 - len(name))
        line = f"{z['rank']:>2}  {name} {dots}"
        nchar = int(len(line) * min(1, z["k"] * 1.2)) if z["k"] < 1 else len(line)
        col = mix(ink, (200, 30, 30), z["flip"])
        if z["cur"]:
            d.rectangle([14, y - 17, 446, y + 17], fill=(222, 220, 212, 255))
        d.text((24, y), line[:nchar], font=monob, fill=col + (255,), anchor="lm")
        pts = "+".join(_pts(z["pkt"][w]) for w in P)
        pop = max(z["pop"].values())
        d.text((356, y), pts, font=mono, fill=mix(mix((248, 246, 240), ink, z["k"]), (200, 30, 30), pop) + (255,),
               anchor="rm")
        d.text((436, y), f"{z['tot_s']:>2}", font=monob, fill=mix((248, 246, 240), ink, z["k"]) + (255,), anchor="rm")
    y = 182 + len(Z) * RH - 10
    d.text((230, y), "=" * 34, font=mono, fill=ink, anchor="mm")
    best = min(Z, key=lambda z: z["rank"])
    d.text((24, y + 30), str(ctx.opt("sieger_text", "TAGESSIEGER")), font=monob, fill=ink, anchor="lm")
    d.text((436, y + 30), best["name"].upper(), font=monob, fill=ink, anchor="rm")
    r2 = random.Random(7)
    bx = 70
    while bx < 390:
        w = r2.choice([2, 2, 3, 4, 6])
        d.rectangle([bx, y + 56, bx + w - 1, y + 100], fill=ink)
        bx += w + r2.choice([2, 3, 4])
    L.putalpha(ImageChops.multiply(L.getchannel("A"), mask))
    L = L.rotate(-2.2, resample=Image.BICUBIC, expand=True)
    sh = Image.new("RGBA", L.size, (0, 0, 0, 0))
    sh.putalpha(L.getchannel("A").point(lambda v: v * 0.45))
    sh = sh.filter(ImageFilter.GaussianBlur(10))
    out = Image.new("RGBA", (L.width + 30, L.height + 30), (0, 0, 0, 0))
    out.alpha_composite(sh, (16, 18))
    out.alpha_composite(L, (0, 0))
    k = ease(alpha)
    y0 = int(-out.height + k * (out.height + 30)) if alpha < 1 else 30
    y0 = max(-out.height, y0)
    ctx.place(img, out, (ctx.W - out.width - 60, 30), "tr", (0, y0 - 30))


# ------------------------------------------------------------ 7 Regaletikett
def regaletikett(img, ctx: Ctx, t, alpha):
    Z = ctx.tl.zeilen(t)
    if not Z:
        return
    P = ctx.persons
    rot = ctx.color("schild_farbe", (214, 18, 28))
    TW, TH, GAP = 470, 74, 10
    H = 90 + len(Z) * (TH + GAP)
    L = Image.new("RGBA", (TW + 120, H + 40), (0, 0, 0, 0))
    d = ImageDraw.Draw(L)
    d.rectangle([20, 10, 20 + TW, 70], fill=rot)
    d.text((40, 40), str(ctx.opt("ueberschrift", "BESTENLISTE")), font=ft("Anton-Regular.ttf", 38), fill=(255, 255, 255),
           anchor="lm")
    d.text((20 + TW - 16, 40), "PUNKTE", font=ft("Anton-Regular.ttf", 22), fill=(255, 220, 0), anchor="rm")
    for z in Z:
        y = 86 + z["yi"] * (TH + GAP)
        k = z["k"]
        if k <= 0:
            continue
        T = Image.new("RGBA", (TW + 60, TH + 20), (0, 0, 0, 0))
        td = ImageDraw.Draw(T)
        td.rectangle([0, 0, TW + 10, TH + 6], fill=(70, 72, 78, 255))
        td.rectangle([0, 0, TW + 10, 5], fill=(150, 152, 158, 255))
        yel = mix((255, 214, 0), (255, 255, 255), z["flip"] * 0.6)
        td.rectangle([6, 8, TW + 4, TH], fill=yel + (255,))
        td.text((22, TH / 2 + 4), str(z["rank"]), font=ft("Anton-Regular.ttf", 40), fill=rot, anchor="lm")
        td.line([62, 16, 62, TH - 6], fill=(0, 0, 0, 60), width=2)
        td.text((76, TH / 2 - 8), z["name"].upper(), font=ft("ArchivoBlack-Regular.ttf", 28), fill=(20, 20, 20),
                anchor="lm")
        detail = "  ·  ".join(f"{ctx.names[w]} {_pts(z['pkt'][w])}" for w in P)
        td.text((76, TH / 2 + 22), detail, font=font(16), fill=(60, 50, 0), anchor="lm")
        pop = max(z["pop"].values())
        fz = int(56 + 14 * pop)
        td.text((TW - 42, TH / 2 + 6), z["tot_s"], font=ft("Anton-Regular.ttf", fz), fill=rot, anchor="rm")
        td.text((TW - 6, TH / 2 + 18), ",–", font=ft("Anton-Regular.ttf", 26), fill=rot, anchor="rm")
        if z["cur"]:
            td.rectangle([6, TH - 6, TW + 4, TH], fill=rot)
        ang = (1 - k) * 12 * math.cos((1 - k) * 6)
        if ang:
            T = T.rotate(ang, resample=Image.BICUBIC, center=(20, 0))
        composite(L, fade(T, min(1, k * 1.5)), (20, int(y)))
        if z["rank"] == 1 and z["tot"] > 0:
            S = Image.new("RGBA", (110, 110), (0, 0, 0, 0))
            sd = ImageDraw.Draw(S)
            pts = [(55 + (50 if i % 2 == 0 else 38) * math.cos(i * math.pi / 12),
                    55 + (50 if i % 2 == 0 else 38) * math.sin(i * math.pi / 12)) for i in range(24)]
            sd.polygon(pts, fill=rot)
            sd.text((55, 55), str(ctx.opt("stoerer_text", "TOP!")), font=ft("Anton-Regular.ttf", 28), fill=(255, 255, 255),
                    anchor="mm")
            S = S.rotate(14 + 4 * math.sin(t * 3), resample=Image.BICUBIC)
            composite(L, fade(S, k), (TW - 10, int(y) - 30))
    k = ease(alpha)
    ctx.place(img, fade(L, alpha), (ctx.W - TW - 110, 110), "tr", (int((1 - k) * 200), 0))


# ------------------------------------------------------------ 8 LED-Anzeige
DOT = 5


@functools.lru_cache(maxsize=8)
def _dot_pattern(w: int, h: int) -> Image.Image:
    S = DOT
    tile = Image.new("L", (S, S), 0)
    ImageDraw.Draw(tile).ellipse([0.5, 0.5, S - 1.2, S - 1.2], fill=255)
    pattern = Image.new("L", (w, h))
    row = Image.new("L", (w, S))
    for xx in range(0, w, S):
        row.paste(tile, (xx, 0))
    for yy in range(0, h, S):
        pattern.paste(row, (0, yy))
    return pattern


def led(img, ctx: Ctx, t, alpha):
    Z = ctx.tl.zeilen(t)
    if not Z:
        return
    P = ctx.persons
    n = len(P)
    cols, rows = 116, 14 + len(Z) * 11
    low = Image.new("L", (cols, rows), 0)
    ld = ImageDraw.Draw(low)
    fnt = ft("VT323-Regular.ttf", 12)
    msg = str(ctx.opt("lauftext", "+++ DISCOUNTER-CHECK +++ LIVE-WERTUNG +++ ")) or " "
    mlen = max(1, int(ld.textlength(msg, font=fnt)))
    off = int(t * 18) % mlen
    for rep in range(3 + cols // mlen):
        ld.text((-off + rep * ld.textlength(msg, font=fnt), 0), msg, font=fnt, fill=150)
    ld.line([0, 11, cols, 11], fill=60)
    red = Image.new("L", (cols, rows), 0)
    rd = ImageDraw.Draw(red)
    px0 = 72 - (n - 2) * 10
    for z in Z:
        y = 13 + z["yi"] * 11
        if z["k"] < 1 and int(t * 12) % 2 == 0:
            continue
        b = 255 if z["cur"] else 200
        ld.text((1, y), f"{z['rank']}", font=fnt, fill=b)
        ld.text((9, y), z["name"].upper()[:12], font=fnt, fill=b)
        for i, w in enumerate(P):
            (rd if z["pop"][w] > 0.2 else ld).text((px0 + i * 10, y), _pts(z["pkt"][w]), font=fnt, fill=b)
        (rd if z["rank"] == 1 else ld).text((115, y), f"{z['tot_s']:>2}", font=fnt, fill=255, anchor="ra")
    S = DOT
    big = low.resize((cols * S, rows * S), Image.NEAREST)
    bigr = red.resize((cols * S, rows * S), Image.NEAREST)
    pattern = _dot_pattern(big.width, big.height)
    lit = ImageChops.multiply(big, pattern)
    litr = ImageChops.multiply(bigr, pattern)
    PAD = 26
    Wb, Hb = big.width + 2 * PAD, big.height + 2 * PAD
    L = Image.new("RGBA", (Wb, Hb), (0, 0, 0, 0))
    d = ImageDraw.Draw(L)
    d.rounded_rectangle([0, 0, Wb, Hb], 14, fill=(48, 48, 52, 255))
    d.rounded_rectangle([8, 8, Wb - 8, Hb - 8], 8, fill=(10, 9, 8, 255))
    off_dots = Image.new("RGBA", big.size, (40, 26, 8, 0))
    off_dots.putalpha(pattern.point(lambda v: v * 0.55))
    L.alpha_composite(off_dots, (PAD, PAD))
    for layer, col in ((lit, ctx.color("led_farbe", (255, 170, 30))), (litr, ctx.color("led_farbe2", (255, 50, 40)))):
        glow = Image.new("RGBA", big.size, col + (0,))
        glow.putalpha(layer.filter(ImageFilter.GaussianBlur(4)).point(lambda v: min(255, v * 1.6)))
        L.alpha_composite(glow, (PAD, PAD))
        core = Image.new("RGBA", big.size, mix(col, (255, 255, 255), 0.35) + (0,))
        core.putalpha(layer)
        L.alpha_composite(core, (PAD, PAD))
    a = alpha if alpha >= 1 else alpha * (0.6 + 0.4 * (int(t * 30) % 2))
    ctx.place(img, fade(L, a), (ctx.W - Wb - 50, 110), "tr")


# ------------------------------------------------------------ 9 Kreidetafel
def _gauss_noise(w: int, h: int, sigma: float, seed: int) -> Image.Image:
    """Deterministischer Ersatz für Image.effect_noise (Mittel 128)."""
    rnd = random.Random(seed)
    n = w * h
    a, b, c = rnd.randbytes(n), rnd.randbytes(n), rnd.randbytes(n)
    # Summe dreier Gleichverteilungen ~ Normalverteilung (sd 128 -> sigma)
    k = sigma / 127.8
    lut = bytes(max(0, min(255, int(128 + (s - 382.5) * k))) for s in range(766))
    data = bytes(lut[x + y + z] for x, y, z in zip(a, b, c))
    return Image.frombytes("L", (w, h), data)


@functools.lru_cache(maxsize=4)
def _tafel(w: int, h: int):
    r3 = random.Random(11)
    tafel = Image.new("RGBA", (w, h), (34, 44, 40, 255))
    for _ in range(260 * (w * h) // (560 * 760)):     # Wischspuren
        sm = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        x, y = r3.randrange(w), r3.randrange(h)
        ww = r3.randrange(60, 220)
        ImageDraw.Draw(sm).ellipse([x, y, x + ww, y + r3.randrange(10, 40)], fill=(90, 104, 98, r3.randrange(6, 16)))
        tafel.alpha_composite(sm)
    tafel = tafel.filter(ImageFilter.GaussianBlur(6))
    korn = _gauss_noise(w, h, 60, 5).point(lambda v: 255 if v > 120 else int(v * 1.6))
    return tafel, korn


@functools.lru_cache(maxsize=16)
def _tafel_rahmen(Wt: int, H: int):
    """Holzrahmen + Schatten (hängen nur von der Größe ab)."""
    F = Image.new("RGBA", (Wt + 36, H + 36), (0, 0, 0, 0))
    fd = ImageDraw.Draw(F)
    fd.rounded_rectangle([0, 0, Wt + 36, H + 36], 10, fill=(128, 84, 46, 255))
    for i in range(0, Wt + 36, 7):
        fd.line([i, 0, i + 30, H + 36], fill=(110, 70, 38, 60), width=2)
    fd.rounded_rectangle([12, 12, Wt + 24, H + 24], 6, fill=(90, 58, 30, 255))
    sh = Image.new("RGBA", F.size, (0, 0, 0, 0))
    sh.putalpha(F.getchannel("A").point(lambda v: v * 0.5))
    sh = sh.filter(ImageFilter.GaussianBlur(12))
    return F, sh


def kreidetafel(img, ctx: Ctx, t, alpha):
    Z = ctx.tl.zeilen(t)
    if not Z:
        return
    P = ctx.persons
    n = len(P)
    ext = (n - 2) * 60
    kreide_f = "CaveatBrush-Regular.ttf"
    gelb = ctx.color("kreide_akzent", (240, 200, 90))
    weiss = (240, 240, 232)
    pcol = person_colors(n, [(200, 220, 240), (240, 200, 210)])

    def kreide(d, xy, txt, size, fill=weiss, anchor="lm"):
        d.text(xy, txt, font=ft(kreide_f, size), fill=fill, anchor=anchor)

    RH = 66
    H = 150 + len(Z) * RH + 40
    Wt = 560 + ext
    tafel, korn = _tafel(max(560, Wt), max(760, H))
    B = tafel.crop((0, 0, Wt, H))
    C = Image.new("RGBA", (Wt, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(C)
    kreide(d, (Wt / 2, 54), str(ctx.opt("ueberschrift", "Heute im Test")), 54, anchor="mm")
    d.line([150 + ext / 2, 86, 410 + ext / 2, 82], fill=gelb + (220,), width=4)
    xs = [Wt - 150 - ext + i * 60 for i in range(n)]
    for i, w in enumerate(P):
        kreide(d, (xs[i], 118), ctx.names[w], 28, pcol[i], "mm")
    for z in Z:
        y = 160 + z["yi"] * RH
        kk = z["k"]
        kreide(d, (30, y), f"{z['rank']}.", 40, gelb)
        kreide(d, (78, y), z["name"], 46, mix(weiss, (250, 230, 120), z["flip"]))
        for i, w in enumerate(P):
            hist = ctx.tl.verlauf(z["p"], w, t)
            x = xs[i]
            if len(hist) > 1:        # Korrektur: alte Zahl durchgestrichen
                kreide(d, (x - 14, y - 16), format_points(hist[-2]), 30, (170, 170, 165), "mm")
                d.line([x - 26, y - 6, x - 2, y - 26], fill=(240, 120, 120, 230), width=3)
            pop = z["pop"][w]
            kreide(d, (x, y), _pts(z["pkt"][w], "–"), int(44 + 10 * pop), pcol[i], "mm")
        kreide(d, (Wt - 34, y), z["tot_s"], 48, (250, 250, 245), "mm")
        if z["rank"] == 1 and z["tot"] > 0:     # Kringel um den Sieger
            d.ellipse([Wt - 64, y - 30, Wt - 4, y + 30], outline=gelb + (230,), width=4)
        if z["cur"]:
            d.line([78, y + 26, 78 + d.textlength(z["name"], font=ft(kreide_f, 46)), y + 24], fill=gelb + (200,), width=3)
        if kk < 1:   # Wischen beim Einblenden: Zeile von links aufdecken
            cut = int(Wt * kk)
            d.rectangle([cut, y - RH / 2, Wt, y + RH / 2], fill=(0, 0, 0, 0))
    C.putalpha(ImageChops.multiply(C.getchannel("A"), korn.crop((0, 0, Wt, H))))
    B.alpha_composite(C)
    Fr, sh = _tafel_rahmen(Wt, H)
    F = Fr.copy()
    F.alpha_composite(B, (18, 18))
    O = Image.new("RGBA", (F.width + 30, F.height + 30), (0, 0, 0, 0))
    O.alpha_composite(sh, (12, 16))
    O.alpha_composite(F)
    k = back(alpha) if alpha < 1 else 1
    O2 = O.rotate((1 - k) * -6 + float(ctx.opt("neigung", 1.2)), resample=Image.BICUBIC, expand=True)
    ctx.place(img, fade(O2, min(1, alpha * 2)), (ctx.W - O2.width - 40, 100), "tr", (0, int((1 - k) * 60)))


# ------------------------------------------------------------ 10 Pop-Art
PAST = [(255, 214, 102), (255, 158, 196), (125, 226, 209), (180, 167, 255), (255, 176, 102), (158, 214, 255),
        (196, 240, 120)]


def popart(img, ctx: Ctx, t, alpha):
    Z = ctx.tl.zeilen(t)
    if not Z:
        return
    P = ctx.persons
    n = len(P)
    ext = (n - 2) * 58
    RH, W = 70, 600 + ext
    H = 110 + len(Z) * (RH + 12)
    L = Image.new("RGBA", (W + 40, H + 40), (0, 0, 0, 0))
    d = ImageDraw.Draw(L)

    def box(x0, y0, x1, y1, fill, sh=8, r=14):
        d.rounded_rectangle([x0 + sh, y0 + sh, x1 + sh, y1 + sh], r, fill=(0, 0, 0, 255))
        d.rounded_rectangle([x0, y0, x1, y1], r, fill=fill, outline=(0, 0, 0, 255), width=4)

    box(10, 10, 360, 78, (255, 255, 255, 255))
    d.text((30, 46), str(ctx.opt("ueberschrift", "PUNKTESTAND")), font=ft("RubikMonoOne-Regular.ttf", 28), fill=(0, 0, 0),
           anchor="lm")
    for z in Z:
        col = PAST[(z["p"] - 1) % len(PAST)]
        kb = back(z["k"]) if z["k"] < 1 else 1
        y = 100 + z["yi"] * (RH + 12)
        x0 = 10 + (1 - kb) * -W
        h = RH * (0.6 + 0.4 * kb) if z["k"] < 1 else RH
        box(x0, y, x0 + W - 60, y + h, col + (255,), sh=6 if not z["cur"] else 10)
        d.ellipse([x0 + 14, y + 11, x0 + 62, y + 59], fill=(0, 0, 0))
        d.text((x0 + 38, y + 35), str(z["rank"]), font=ft("Bungee-Regular.ttf", 26), fill=(255, 255, 255), anchor="mm")
        d.text((x0 + 78, y + 37), z["name"].upper(), font=ft("Bungee-Regular.ttf", 30), fill=(0, 0, 0), anchor="lm")
        for i, w in enumerate(P):
            cx = x0 + W - 290 - ext + i * 58
            pp = z["pop"][w]
            r = 22 + 8 * pp
            d.ellipse([cx - r, y + 35 - r, cx + r, y + 35 + r], fill=(255, 255, 255), outline=(0, 0, 0), width=3)
            d.text((cx, y + 36), _pts(z["pkt"][w]), font=font(int(24 + 8 * pp)), fill=(0, 0, 0), anchor="mm")
        d.text((x0 + W - 200, y + 36), "=", font=ft("Bungee-Regular.ttf", 26), fill=(0, 0, 0), anchor="mm")
        S = Image.new("RGBA", (110, 80), (0, 0, 0, 0))
        sd = ImageDraw.Draw(S)
        sd.rounded_rectangle([6, 6, 104, 74], 12, fill=(0, 0, 0))
        sd.rounded_rectangle([0, 0, 98, 68], 12, fill=(255, 255, 255) if z["rank"] != 1 else (255, 60, 90),
                             outline=(0, 0, 0), width=4)
        sd.text((49, 35), z["tot_s"], font=ft("Bungee-Regular.ttf", 36),
                fill=(0, 0, 0) if z["rank"] != 1 else (255, 255, 255), anchor="mm")
        S = S.rotate(-6 if z["rank"] % 2 else 5, resample=Image.BICUBIC, expand=True)
        composite(L, S, (int(x0 + W - 170), int(y - 8)))
    k = back(alpha) if alpha < 1 else 1
    sc = max(0.05, k)
    L2 = L.resize((max(1, int(L.width * sc)), max(1, int(L.height * sc))), Image.BICUBIC) if sc != 1 else L
    ctx.place(img, fade(L2, min(1, alpha * 2)), (40, 140), "tl")


STYLES = {"kassenbon": kassenbon, "regaletikett": regaletikett, "led": led, "kreidetafel": kreidetafel, "popart": popart}
#: Stile, die sich auch ohne Ereignis ständig bewegen (Lauftext, wackelnder Störer)
CONTINUOUS = {"led", "regaletikett"}
