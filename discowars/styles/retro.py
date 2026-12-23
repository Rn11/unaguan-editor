"""Stile 6-10 aus dem Prototyp (stile2.py): Kassenbon, Regaletikett, LED-Anzeige, Kreidetafel, Pop-Art."""
from __future__ import annotations

import functools
import math
import operator
import random

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from .common import (Ctx, back, composite, draw_fit, ease, fade, fit_text, font, format_points, ft, mix,
                     person_colors, rotate_like_last)


def _pts(v, dash="-"):
    return dash if v is None else format_points(v)


# ------------------------------------------------------------ 6 Kassenbon
PAPIER = (248, 246, 240)


@functools.lru_cache(maxsize=4)
def _papier(h: int, col=PAPIER) -> Image.Image:
    rnd = random.Random(3)
    h = max(900, h)
    papier = Image.new("RGBA", (460, h), tuple(col) + (255,))
    pd = ImageDraw.Draw(papier)
    dr, dg, db = col[0] - 248, col[1] - 246, col[2] - 240     # Körnung im Farbton des Papiers

    def c(v):
        return max(0, min(255, v))
    for _ in range(9000 * h // 900):
        x, y = rnd.randrange(460), rnd.randrange(h)
        g = rnd.randrange(225, 248)
        pd.point((x, y), fill=(c(g + dr), c(g + dg), c(g - 4 + db), 255))
    return papier


BON_WINKEL = -2.2
_bon_schatten_cache: dict[int, Image.Image] = {}


def _bon_schatten(h: int, mask: Image.Image) -> Image.Image:
    """Fläche für den gedrehten Bon mit seinem Schatten (hängt nur von der Länge ab: der Bon ist deckend)."""
    out = _bon_schatten_cache.get(h)
    if out is None:
        a = Image.new("RGBA", mask.size, (0, 0, 0, 0))
        a.putalpha(mask)
        a = a.rotate(BON_WINKEL, resample=Image.BICUBIC, expand=True)
        sh = Image.new("RGBA", a.size, (0, 0, 0, 0))
        sh.putalpha(a.getchannel("A").point(lambda v: v * 0.45))
        sh = sh.filter(ImageFilter.GaussianBlur(10))
        out = Image.new("RGBA", (a.width + 30, a.height + 30), (0, 0, 0, 0))
        out.alpha_composite(sh, (16, 18))
        if len(_bon_schatten_cache) >= 4:
            _bon_schatten_cache.clear()
        _bon_schatten_cache[h] = out
    return out.copy()


def kassenbon(img, ctx: Ctx, t, alpha):
    Z = ctx.tl.zeilen(t)
    if not Z:
        return
    P = ctx.persons
    mono, monob = ft("CourierPrime-Regular.ttf", 22), ft("CourierPrime-Bold.ttf", 24)
    ink = ctx.color("tinte", (38, 38, 44))
    paper = ctx.color("tabelle_hg", PAPIER)
    rot = ctx.color("rotstift", (200, 30, 30))
    RH = 40
    H = 200 + len(Z) * RH + 150
    L = _papier(H, paper).crop((0, 0, 460, H))
    d = ImageDraw.Draw(L)
    zz = [(0, H - 14)] + [(x, H - (14 if (x // 12) % 2 == 0 else 0)) for x in range(0, 461, 12)] + [(460, H - 14)]
    mask = Image.new("L", L.size, 255)
    ImageDraw.Draw(mask).polygon([(0, H)] + zz + [(460, H)], fill=0)
    draw_fit(d, (230, 34), str(ctx.opt("ueberschrift", "DISCOUNTER-CHECK")), "CourierPrime-Bold.ttf", 30, 420,
             fill=ink, anchor="mm")
    draw_fit(d, (230, 66), str(ctx.opt("unterzeile", "Filiale: Wohnzimmer  *  Kasse 1")), "CourierPrime-Regular.ttf", 22,
             420, fill=ink, anchor="mm")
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
        pts = "+".join(_pts(z["pkt"][w]) for w in P)
        room = 356 - d.textlength(pts, font=mono) - 12 - 24     # Platz für Rang + Artikel + Punkte-Leader
        nd = max(2, 14 - len(name))
        while nd > 2 and d.textlength(f"{z['rank']:>2}  {name} " + "." * nd, font=monob) > room:
            nd -= 1
        head = f"{z['rank']:>2}  "
        name = fit_text(d, name, "CourierPrime-Bold.ttf", 24, room - d.textlength(head + " " + "." * nd, font=monob),
                        min_scale=1.0)[1]
        line = f"{head}{name} {'.' * nd}"
        nchar = int(len(line) * min(1, z["k"] * 1.2)) if z["k"] < 1 else len(line)
        col = mix(ink, rot, z["flip"])
        if z["cur"]:
            d.rectangle([14, y - 17, 446, y + 17], fill=ctx.color("markierung", (222, 220, 212)) + (255,))
        d.text((24, y), line[:nchar], font=monob, fill=col + (255,), anchor="lm")
        pop = max(z["pop"].values())
        d.text((356, y), pts, font=mono, fill=mix(mix(paper, ink, z["k"]), rot, pop) + (255,),
               anchor="rm")
        d.text((436, y), f"{z['tot_s']:>2}", font=monob, fill=mix(paper, ink, z["k"]) + (255,), anchor="rm")
    y = 182 + len(Z) * RH - 10
    d.text((230, y), "=" * 34, font=mono, fill=ink, anchor="mm")
    best = min(Z, key=lambda z: z["rank"])
    _, st = draw_fit(d, (24, y + 30), str(ctx.opt("sieger_text", "TAGESSIEGER")), "CourierPrime-Bold.ttf", 24, 200,
                     fill=ink, anchor="lm", min_scale=1.0)
    draw_fit(d, (436, y + 30), best["name"].upper(), "CourierPrime-Bold.ttf", 24,
             436 - 24 - d.textlength(st, font=monob) - 16, fill=ink, anchor="rm", min_scale=1.0)
    r2 = random.Random(7)
    bx = 70
    while bx < 390:
        w = r2.choice([2, 2, 3, 4, 6])
        d.rectangle([bx, y + 56, bx + w - 1, y + 100], fill=ink)
        bx += w + r2.choice([2, 3, 4])
    L.putalpha(ImageChops.multiply(L.getchannel("A"), mask))
    out = _bon_schatten(H, mask)
    out.alpha_composite(rotate_like_last("kassenbon", L, BON_WINKEL), (0, 0))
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
    weiss = ctx.color("schild_schrift", (255, 255, 255))
    gelb = ctx.color("etikett", (255, 214, 0))
    schwarz = ctx.color("etikett_schrift", (20, 20, 20))
    schiene = ctx.color("schiene", (70, 72, 78))
    kante = (150, 152, 158) if schiene == (70, 72, 78) else mix(schiene, (255, 255, 255), 0.43)
    detail_c = (60, 50, 0) if (gelb, schwarz) == ((255, 214, 0), (20, 20, 20)) else mix(schwarz, gelb, 0.2)
    punkte_c = (255, 220, 0) if gelb == (255, 214, 0) else gelb
    TW, TH, GAP = 470, 74, 10
    H = 90 + len(Z) * (TH + GAP)
    L = Image.new("RGBA", (TW + 120, H + 40), (0, 0, 0, 0))
    d = ImageDraw.Draw(L)
    d.rectangle([20, 10, 20 + TW, 70], fill=rot)
    draw_fit(d, (40, 40), str(ctx.opt("ueberschrift", "BESTENLISTE")), "Anton-Regular.ttf", 38, TW - 140,
             fill=weiss, anchor="lm")
    d.text((20 + TW - 16, 40), "PUNKTE", font=ft("Anton-Regular.ttf", 22), fill=punkte_c, anchor="rm")
    for z in Z:
        y = 86 + z["yi"] * (TH + GAP)
        k = z["k"]
        if k <= 0:
            continue
        T = Image.new("RGBA", (TW + 60, TH + 20), (0, 0, 0, 0))
        td = ImageDraw.Draw(T)
        td.rectangle([0, 0, TW + 10, TH + 6], fill=schiene + (255,))
        td.rectangle([0, 0, TW + 10, 5], fill=kante + (255,))
        yel = mix(gelb, (255, 255, 255), z["flip"] * 0.6)
        td.rectangle([6, 8, TW + 4, TH], fill=yel + (255,))
        td.text((22, TH / 2 + 4), str(z["rank"]), font=ft("Anton-Regular.ttf", 40), fill=rot, anchor="lm")
        td.line([62, 16, 62, TH - 6], fill=(0, 0, 0, 60), width=2)
        # Preis-Optik: "14,–" bzw. "17,50" (Nachkommastellen klein)
        euro, _, cent = z["tot_s"].partition(",")
        cent = "," + (cent.ljust(2, "0") if cent else "–")
        pop = max(z["pop"].values())
        fz = int(56 + 14 * pop)
        fs, euro = fit_text(td, euro, "Anton-Regular.ttf", fz, 110 * fz / 56, ellipsis=False)
        td.text((TW - 42, TH / 2 + 6), euro, font=fs, fill=rot, anchor="rm")
        td.text((TW - 6, TH / 2 + 18), cent, font=ft("Anton-Regular.ttf", 26), fill=rot, anchor="rm")
        room = TW - 42 - td.textlength(euro, font=ft("Anton-Regular.ttf", 56)) - 12 - 76
        draw_fit(td, (76, TH / 2 - 8), z["name"].upper(), "ArchivoBlack-Regular.ttf", 28, room, fill=schwarz,
                 anchor="lm")
        detail = "  ·  ".join(f"{ctx.names[w]} {_pts(z['pkt'][w])}" for w in P)
        if td.textlength(detail, font=font(16)) > room:
            detail = "  ·  ".join(f"{ctx.names[w]} {_pts(z['pkt'][w])}" for w in P).replace("  ·  ", " · ")
        draw_fit(td, (76, TH / 2 + 22), detail, font, 16, room, fill=detail_c, anchor="lm", min_scale=0.75)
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
            sd.text((55, 55), str(ctx.opt("stoerer_text", "TOP!")), font=ft("Anton-Regular.ttf", 28), fill=weiss,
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


LED_RAND = 26


@functools.lru_cache(maxsize=4)
def _led_leer(w: int, h: int, gehaeuse, anzeige, led1) -> Image.Image:
    """Gehäuse mit ausgeschalteten LEDs."""
    Wb, Hb = w + 2 * LED_RAND, h + 2 * LED_RAND
    L = Image.new("RGBA", (Wb, Hb), (0, 0, 0, 0))
    d = ImageDraw.Draw(L)
    d.rounded_rectangle([0, 0, Wb, Hb], 14, fill=gehaeuse + (255,))
    d.rounded_rectangle([8, 8, Wb - 8, Hb - 8], 8, fill=anzeige + (255,))
    aus = (40, 26, 8) if led1 == (255, 170, 30) else tuple(int(v * 0.16) for v in led1)   # dunkle LEDs
    off_dots = Image.new("RGBA", (w, h), aus + (0,))
    off_dots.putalpha(_dot_pattern(w, h).point(lambda v: v * 0.55))
    L.alpha_composite(off_dots, (LED_RAND, LED_RAND))
    return L


def led_step(t: float) -> int:
    """Der Lauftext rückt 18-mal pro Sekunde um eine Spalte weiter."""
    return int(t * 18)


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
    off = led_step(t) % mlen
    for rep in range(3 + cols // mlen):
        ld.text((-off + rep * ld.textlength(msg, font=fnt), 0), msg, font=fnt, fill=150)
    ld.line([0, 11, cols, 11], fill=60)
    red = Image.new("L", (cols, rows), 0)
    rd = ImageDraw.Draw(red)
    # Punktespalten: Standard 10 px Raster; breitere Werte ("7,5") -> breiteres Raster, weiter links
    wmax = max([ld.textlength(_pts(z["pkt"][w]), font=fnt) for z in Z for w in P] or [0])
    pitch = 10 if wmax <= 10 else int(math.ceil(wmax)) + 5   # mind. eine LED-Zeichenbreite Abstand
    swid = max(ld.textlength(f"{z['tot_s']:>2}", font=fnt) for z in Z)
    px0 = 72 - (n - 2) * 10
    over = px0 + (n - 1) * pitch + wmax - (115 - swid - 5)
    if over > 0:
        px0 -= int(math.ceil(over))
    for z in Z:
        y = 13 + z["yi"] * 11
        if z["k"] < 1 and int(t * 12) % 2 == 0:
            continue
        b = 255 if z["cur"] else 200
        ld.text((1, y), f"{z['rank']}", font=fnt, fill=b)
        draw_fit(ld, (9, y), z["name"].upper(), "VT323-Regular.ttf", 12, px0 - 2 - 9, fill=b, min_scale=1.0)
        for i, w in enumerate(P):
            (rd if z["pop"][w] > 0.2 else ld).text((px0 + i * pitch, y), _pts(z["pkt"][w]), font=fnt, fill=b)
        (rd if z["rank"] == 1 else ld).text((115, y), f"{z['tot_s']:>2}", font=fnt, fill=255, anchor="ra")
    S = DOT
    big = low.resize((cols * S, rows * S), Image.NEAREST)
    bigr = red.resize((cols * S, rows * S), Image.NEAREST)
    pattern = _dot_pattern(big.width, big.height)
    lit = ImageChops.multiply(big, pattern)
    litr = ImageChops.multiply(bigr, pattern)
    led1, led2 = ctx.color("led_farbe", (255, 170, 30)), ctx.color("led_farbe2", (255, 50, 40))
    L = _led_leer(*big.size, ctx.color("gehaeuse", (48, 48, 52)), ctx.color("anzeige", (10, 9, 8)), led1).copy()
    PAD, Wb = LED_RAND, L.width
    for layer, col in ((lit, led1), (litr, led2)):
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
    data = bytes(map(lut.__getitem__, map(operator.add, map(operator.add, a, b), c)))
    return Image.frombytes("L", (w, h), data)


TAFEL = (34, 44, 40)
RAHMEN = (128, 84, 46)


@functools.lru_cache(maxsize=4)
def _tafel(w: int, h: int, col=TAFEL):
    r3 = random.Random(11)
    tafel = Image.new("RGBA", (w, h), tuple(col) + (255,))
    wisch = tuple(min(255, v + d) for v, d in zip(col, (56, 60, 58)))
    for _ in range(260 * (w * h) // (560 * 760)):     # Wischspuren
        x, y = r3.randrange(w), r3.randrange(h)
        ww, hh = r3.randrange(60, 220), r3.randrange(10, 40)
        sm = Image.new("RGBA", (ww + 1, hh + 1), (0, 0, 0, 0))      # nur so groß wie die Spur
        ImageDraw.Draw(sm).ellipse([0, 0, ww, hh], fill=wisch + (r3.randrange(6, 16),))
        composite(tafel, sm.crop((0, 0, min(ww + 1, w - x), min(hh + 1, h - y))), (x, y))
    tafel = tafel.filter(ImageFilter.GaussianBlur(6))
    return tafel, _korn(w, h)


@functools.lru_cache(maxsize=4)
def _korn(w: int, h: int) -> Image.Image:
    """Kreide-Körnung (unabhängig von der Tafelfarbe, daher eigener Cache)."""
    return _gauss_noise(w, h, 60, 5).point(lambda v: 255 if v > 120 else int(v * 1.6))


@functools.lru_cache(maxsize=16)
def _tafel_rahmen(Wt: int, H: int, col=RAHMEN):
    """Holzrahmen + Schatten (hängen nur von Größe und Farbe ab)."""
    if tuple(col) == RAHMEN:
        maser, innen = (110, 70, 38), (90, 58, 30)
    else:
        maser, innen = mix(col, (0, 0, 0), 0.14), mix(col, (0, 0, 0), 0.3)
    F = Image.new("RGBA", (Wt + 36, H + 36), (0, 0, 0, 0))
    fd = ImageDraw.Draw(F)
    fd.rounded_rectangle([0, 0, Wt + 36, H + 36], 10, fill=tuple(col) + (255,))
    for i in range(0, Wt + 36, 7):
        fd.line([i, 0, i + 30, H + 36], fill=maser + (60,), width=2)
    fd.rounded_rectangle([12, 12, Wt + 24, H + 24], 6, fill=innen + (255,))
    sh = Image.new("RGBA", F.size, (0, 0, 0, 0))
    sh.putalpha(F.getchannel("A").point(lambda v: v * 0.5))
    sh = sh.filter(ImageFilter.GaussianBlur(12))
    return F, sh


@functools.lru_cache(maxsize=8)
def _tafel_leer(Wt: int, H: int, col, rahmen):
    """Unbeschriebene Tafel mit Rahmen und Schatten, dazu die Kreide-Körnung in Tafelgröße."""
    tafel, korn = _tafel(max(560, Wt), max(760, H), col)
    Fr, sh = _tafel_rahmen(Wt, H, rahmen)
    F = Fr.copy()
    F.alpha_composite(tafel.crop((0, 0, Wt, H)), (18, 18))
    O = Image.new("RGBA", (F.width + 30, F.height + 30), (0, 0, 0, 0))
    O.alpha_composite(sh, (12, 16))
    O.alpha_composite(F)
    return O, korn.crop((0, 0, Wt, H))


def kreidetafel(img, ctx: Ctx, t, alpha):
    Z = ctx.tl.zeilen(t)
    if not Z:
        return
    P = ctx.persons
    n = len(P)
    ext = (n - 2) * 60
    kreide_f = "CaveatBrush-Regular.ttf"
    gelb = ctx.color("kreide_akzent", (240, 200, 90))
    weiss = ctx.color("kreide", (240, 240, 232))
    summe_c = (250, 250, 245) if weiss == (240, 240, 232) else weiss
    pcol = person_colors(n, [ctx.color("kreide_p1", (200, 220, 240)), ctx.color("kreide_p2", (240, 200, 210))])

    def kreide(d, xy, txt, size, fill=weiss, anchor="lm"):
        d.text(xy, txt, font=ft(kreide_f, size), fill=fill, anchor=anchor)

    RH = 66
    H = 150 + len(Z) * RH + 40
    Wt = 560 + ext
    leer, korn = _tafel_leer(Wt, H, ctx.color("tafel", TAFEL), ctx.color("rahmen", RAHMEN))
    C = Image.new("RGBA", (Wt, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(C)
    def kreide_fit(d, xy, txt, size, max_w, fill=weiss, anchor="lm", **kw):
        return draw_fit(d, xy, txt, kreide_f, size, max_w, fill=fill, anchor=anchor, **kw)

    kreide_fit(d, (Wt / 2, 54), str(ctx.opt("ueberschrift", "Heute im Test")), 54, Wt - 60, anchor="mm")
    d.line([150 + ext / 2, 86, 410 + ext / 2, 82], fill=gelb + (220,), width=4)
    xs = [Wt - 150 - ext + i * 60 for i in range(n)]
    # Summe ("14,5") in den Kringel: Kringel ggf. breiter, Punktespalten ggf. etwas nach links
    sum_f = [fit_text(d, z["tot_s"], kreide_f, 48, 56, min_scale=0.75, ellipsis=False) for z in Z]
    sw = max(d.textlength(tx, font=f) for f, tx in sum_f)
    sr = max(30, int(math.ceil(sw / 2)) + 5)
    sx = Wt - 4 - sr
    wp = max([d.textlength(_pts(z["pkt"][w], "–"), font=ft(kreide_f, 44)) for z in Z for w in P] or [0])
    need = xs[-1] + min(52, wp) / 2 + 6 - (sx - sr)
    if need > 0:
        xs = [x - int(math.ceil(need)) for x in xs]
    for i, w in enumerate(P):
        kreide_fit(d, (xs[i], 118), ctx.names[w], 28, 56, pcol[i], "mm")
    for z in Z:
        y = 160 + z["yi"] * RH
        kk = z["k"]
        kreide(d, (30, y), f"{z['rank']}.", 40, gelb)
        nf, nm = kreide_fit(d, (78, y), z["name"], 46, xs[0] - 28 - 10 - 78, mix(weiss, (250, 230, 120), z["flip"]))
        for i, w in enumerate(P):
            hist = ctx.tl.verlauf(z["p"], w, t)
            x = xs[i]
            if len(hist) > 1:        # Korrektur: alte Zahl durchgestrichen
                kreide(d, (x - 14, y - 16), format_points(hist[-2]), 30, (170, 170, 165), "mm")
                d.line([x - 26, y - 6, x - 2, y - 26], fill=(240, 120, 120, 230), width=3)
            pop = z["pop"][w]
            fz = int(44 + 10 * pop)
            kreide_fit(d, (x, y), _pts(z["pkt"][w], "–"), fz, 52 * fz / 44, pcol[i], "mm", ellipsis=False)
        # Summe: in den Kringel und mit Abstand zur letzten Punktespalte
        kreide_fit(d, (sx, y), z["tot_s"], 48, 56, summe_c, "mm", min_scale=0.75, ellipsis=False)
        if z["rank"] == 1 and z["tot"] > 0:     # Kringel um den Sieger
            d.ellipse([sx - sr, y - 30, sx + sr, y + 30], outline=gelb + (230,), width=4)
        if z["cur"]:
            d.line([78, y + 26, 78 + d.textlength(nm, font=nf), y + 24], fill=gelb + (200,), width=3)
        if kk < 1:   # Wischen beim Einblenden: Zeile von links aufdecken
            cut = int(Wt * kk)
            d.rectangle([cut, y - RH / 2, Wt, y + RH / 2], fill=(0, 0, 0, 0))
    C.putalpha(ImageChops.multiply(C.getchannel("A"), korn))
    O = leer.copy()
    O.alpha_composite(C, (18, 18))
    k = back(alpha) if alpha < 1 else 1
    O2 = rotate_like_last("kreidetafel", O, (1 - k) * -6 + float(ctx.opt("neigung", 1.2)))
    if alpha < 0.5:
        O2 = O2.copy()          # fade ändert das Bild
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

    ink = ctx.color("umrandung", (0, 0, 0))
    feld = ctx.color("feld", (255, 255, 255))
    sieger = ctx.color("sieger", (255, 60, 90))
    past = [ctx.color(f"zeile{i + 1}", c) for i, c in enumerate(PAST)]

    def box(x0, y0, x1, y1, fill, sh=8, r=14):
        d.rounded_rectangle([x0 + sh, y0 + sh, x1 + sh, y1 + sh], r, fill=ink + (255,))
        d.rounded_rectangle([x0, y0, x1, y1], r, fill=fill, outline=ink + (255,), width=4)

    box(10, 10, 360, 78, feld + (255,))
    draw_fit(d, (30, 46), str(ctx.opt("ueberschrift", "PUNKTESTAND")), "RubikMonoOne-Regular.ttf", 28, 360 - 30 - 14,
             fill=ink, anchor="lm")
    for z in Z:
        col = past[(z["p"] - 1) % len(past)]
        kb = back(z["k"]) if z["k"] < 1 else 1
        y = 100 + z["yi"] * (RH + 12)
        x0 = 10 + (1 - kb) * -W
        h = RH * (0.6 + 0.4 * kb) if z["k"] < 1 else RH
        box(x0, y, x0 + W - 60, y + h, col + (255,), sh=6 if not z["cur"] else 10)
        d.ellipse([x0 + 14, y + 11, x0 + 62, y + 59], fill=ink)
        d.text((x0 + 38, y + 35), str(z["rank"]), font=ft("Bungee-Regular.ttf", 26), fill=feld, anchor="mm")
        draw_fit(d, (x0 + 78, y + 37), z["name"].upper(), "Bungee-Regular.ttf", 30, W - 290 - ext - 30 - 12 - 78,
                 fill=ink, anchor="lm")
        for i, w in enumerate(P):
            cx = x0 + W - 290 - ext + i * 58
            pp = z["pop"][w]
            r = 22 + 8 * pp
            d.ellipse([cx - r, y + 35 - r, cx + r, y + 35 + r], fill=feld, outline=ink, width=3)
            fz = int(24 + 8 * pp)
            draw_fit(d, (cx, y + 36), _pts(z["pkt"][w]), font, fz, 2 * r - 8, fill=ink, anchor="mm", ellipsis=False)
        d.text((x0 + W - 200, y + 36), "=", font=ft("Bungee-Regular.ttf", 26), fill=ink, anchor="mm")
        S = Image.new("RGBA", (110, 80), (0, 0, 0, 0))
        sd = ImageDraw.Draw(S)
        sd.rounded_rectangle([6, 6, 104, 74], 12, fill=ink)
        sd.rounded_rectangle([0, 0, 98, 68], 12, fill=feld if z["rank"] != 1 else sieger,
                             outline=ink, width=4)
        draw_fit(sd, (49, 35), z["tot_s"], "Bungee-Regular.ttf", 36, 84,
                 fill=ink if z["rank"] != 1 else feld, anchor="mm", ellipsis=False)
        S = S.rotate(-6 if z["rank"] % 2 else 5, resample=Image.BICUBIC, expand=True)
        composite(L, S, (int(x0 + W - 170), int(y - 8)))
    k = back(alpha) if alpha < 1 else 1
    sc = max(0.05, k)
    L2 = L.resize((max(1, int(L.width * sc)), max(1, int(L.height * sc))), Image.BICUBIC) if sc != 1 else L
    ctx.place(img, fade(L2, min(1, alpha * 2)), (40, 140), "tl")


STYLES = {"kassenbon": kassenbon, "regaletikett": regaletikett, "led": led, "kreidetafel": kreidetafel, "popart": popart}
#: Stile, die sich auch ohne Ereignis ständig bewegen (Lauftext, wackelnder Störer)
CONTINUOUS = {"led", "regaletikett"}
CONTINUOUS_STEP = {"led": led_step}
