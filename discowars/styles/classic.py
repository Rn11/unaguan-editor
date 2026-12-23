"""Stile 1-5 aus dem Prototyp: Karte, Balken, Show, Sport, Säulen."""
from __future__ import annotations

import math

from PIL import Image, ImageDraw

from .common import Ctx, draw_fit, fit_text, ease, fade, font, format_points, mix, person_colors, sigma_font


def _pts(v):
    return format_points(v)


def _band(ctx: Ctx, hg, hg_default, a, a_bg):
    """Halbtransparentes Schrift-Band auf dem Tabellengrund.

    ImageDraw ersetzt Pixel (kein Überblenden): im Originalentwurf scheint dort das
    Video leicht durch. Bei geändertem Tabellengrund wird stattdessen deckend
    gemischt, sonst entstünden auf hellem Grund dunkle Löcher.
    """
    if hg == hg_default:
        return ctx.text + (int(a),)
    return mix(hg, ctx.text, a / 255) + (ctx.alpha(a_bg),)


# ------------------------------------------------------------ 1 Karte
def karte(img, ctx: Ctx, t, alpha):
    Z = ctx.tl.zeilen(t)
    if not Z:
        return
    P = ctx.persons
    n = len(P)
    ext = (n - 2) * 70
    W, RH, HEAD = 500 + ext, 58, 74
    H = HEAD + len(Z) * RH + 14
    layer = Image.new("RGBA", (W + 40, H + 40), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    ox, oy = 20, 20
    d.rounded_rectangle([ox, oy, ox + W, oy + H], 18, fill=ctx.karte)
    d.rounded_rectangle([ox, oy, ox + W, oy + 6], 3, fill=ctx.akzent)
    cols = [ox + W - 120 - (n - 1 - i) * 70 for i in range(n)]
    cs = ox + W - 46
    CWP = 62                                   # Breite einer Punktespalte
    draw_fit(d, (ox + 24, oy + 38), ctx.title, font, 22, cols[0] - CWP / 2 - 10 - (ox + 24), fill=ctx.akzent,
             anchor="lm")
    for i, w in enumerate(P):
        draw_fit(d, (cols[i], oy + 40), ctx.names[w], font, 18, CWP, fill=ctx.grau, anchor="mm")
    d.text((cs, oy + 40), "Σ", font=sigma_font(18), fill=ctx.grau, anchor="mm")
    for z in Z:
        slide = (1 - z["k"]) * 60
        ra = z["k"]
        y = oy + HEAD + z["yi"] * RH
        if z["cur"]:
            d.rounded_rectangle([ox + 10, y + 3, ox + W - 10, y + RH - 3], 12, fill=ctx.akzent + (int(70 * ra),))
        rank = z["rank"]
        rc = ctx.gold if rank == 1 and z["tot"] > 0 else ctx.grau
        a8 = int(255 * ra)
        d.text((ox + 36 + slide, y + RH / 2), f"{rank}.", font=font(26), fill=rc + (a8,), anchor="mm")
        fa = ease((t - z["flip_t"]) / 0.5) if z["aufgedeckt"] else 1
        draw_fit(d, (ox + 70 + slide, y + RH / 2), z["name"], font, 30, cols[0] - CWP / 2 - 8 - (ox + 70),
                 fill=ctx.text + (int(a8 * (0.3 + 0.7 * fa)),), anchor="lm")
        for i, w in enumerate(P):
            pop = z["pop"][w]
            colr = mix(ctx.text, ctx.akzent, pop)
            fz = int(30 + 10 * pop)
            draw_fit(d, (cols[i] + slide, y + RH / 2), _pts(z["pkt"][w]), font, fz, (CWP - 6) * fz / 30,
                     fill=colr + (a8,), anchor="mm", ellipsis=False)
        draw_fit(d, (cs + slide, y + RH / 2), z["tot_s"], font, 34, 2 * min(46 - 8, cs - cols[-1] - CWP / 2),
                 fill=(ctx.gold if rank == 1 else ctx.text) + (a8,), anchor="mm", ellipsis=False)
    fade(layer, alpha)
    dx = int((1 - ease(alpha)) * 80)
    x0 = ctx.W - 550 - ext          # 1370 bei 1920 Breite (wie im Prototyp)
    ctx.place(img, layer, (x0 - 20, 150 - 20), "tr", (dx, 0))


# ------------------------------------------------------------ 2 Balken
def balken(img, ctx: Ctx, t, alpha):
    Z = ctx.tl.zeilen(t)
    if not Z:
        return
    P = ctx.persons
    n = len(P)
    ext = (n - 2) * 90
    W, RH, HEAD = 620 + ext, 50, 64
    H = HEAD + len(Z) * RH + 16
    L = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(L)
    hg = ctx.color("tabelle_hg", (10, 10, 12))
    d.rounded_rectangle([0, 0, W, H], 20, fill=hg + (ctx.alpha(200),))
    colors = person_colors(n, [ctx.akzent, ctx.color("farbe_p2", (90, 170, 255))])
    lx0 = W - 120 - (n - 1) * 90
    draw_fit(d, (24, 22), ctx.title, font, 22, lx0 - 12 - 24, fill=ctx.akzent)
    for i, w in enumerate(P):
        lx = W - 120 - (n - 1 - i) * 90
        d.rounded_rectangle([lx, 26, lx + 14, 40], 3, fill=colors[i])
        draw_fit(d, (lx + 20, 33), ctx.names[w], font, 18, 90 - 8 - 20,
                 fill=ctx.grau, anchor="lm")
    # Summenspalte: breit genug für die breiteste Summe (z. B. "17,5"), mind. wie entworfen
    sw = max(d.textlength(z["tot_s"], font=font(34)) for z in Z)
    BX, BW = 230, W - 230 - max(70, int(sw) + 24 + 10)
    maxp = 10 * n
    for z in Z:
        y = HEAD + z["yi"] * RH
        a8 = int(255 * z["k"])
        if z["cur"]:
            d.rounded_rectangle([8, y + 2, W - 8, y + RH - 2], 12, fill=_band(ctx, hg, (10, 10, 12), 28 * z["k"], 200))
        d.text((26, y + RH / 2), str(z["rank"]), font=font(26),
               fill=(ctx.gold if z["rank"] == 1 else ctx.grau) + (a8,), anchor="lm")
        draw_fit(d, (60, y + RH / 2), z["name"], font, 26, BX - 10 - 60, fill=mix(ctx.text, ctx.gold, z["flip"]) + (a8,),
                 anchor="lm")
        grow = z["k"]
        d.rounded_rectangle([BX, y + 13, BX + BW, y + RH - 13], 8, fill=_band(ctx, hg, (10, 10, 12), 22, 200))
        x = BX
        for i, w in enumerate(P):
            v = z["pkt"][w] or 0
            wv = BW * v / maxp * grow
            if wv > 2:
                d.rounded_rectangle([x, y + 13, x + wv, y + RH - 13], 8,
                                    fill=mix(colors[i], (255, 255, 255), z["pop"][w]) + (a8,))
            if wv > 24:
                draw_fit(d, (x + wv - 10, y + RH / 2), _pts(v), font, 18, wv - 14, fill=(0, 0, 0, a8),
                         anchor="rm", ellipsis=False)
            x += wv + 3
        draw_fit(d, (W - 24, y + RH / 2), z["tot_s"], font, 34, W - 24 - (BX + BW + 8),
                 fill=(ctx.gold if z["rank"] == 1 else ctx.text) + (a8,), anchor="rm", ellipsis=False)
    dy = int((1 - ease(alpha)) * 40)
    ctx.place(img, fade(L, alpha), (40, ctx.H - 80 - H - 20), "bl", (0, dy))


# ------------------------------------------------------------ 3 Show
def show(img, ctx: Ctx, t, alpha):
    Z = ctx.tl.zeilen(t)
    if not Z:
        return
    dim = Image.new("RGBA", img.size, (0, 0, 0, int(110 * alpha)))
    if img.getbbox() is None:       # Tabelle allein (Export): nichts zu verrechnen
        img.paste(dim)
    else:
        img.alpha_composite(dim)
    P = ctx.persons
    n = len(P)
    ext = (n - 2) * 100
    W, RH, HEAD = 980 + ext, 78, 110
    H = HEAD + len(Z) * RH + 20
    L = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(L)
    hg = ctx.color("tabelle_hg", (20, 18, 24))
    d.rounded_rectangle([0, 0, W, H], 28, fill=hg + (ctx.alpha(245),),
                        outline=ctx.text + (40,), width=2)
    draw_fit(d, (W / 2, 52), ctx.title, font, 40, W - 80, fill=ctx.text, anchor="mm")
    d.line([W / 2 - 60, 84, W / 2 + 60, 84], fill=ctx.akzent, width=4)
    cols = [W - 190 - (n - 1 - i) * 100 for i in range(n)]
    ctot = W - 70
    for i, w in enumerate(P):
        draw_fit(d, (cols[i], 96), ctx.names[w], font, 16, 90, fill=ctx.grau, anchor="mm")
    draw_fit(d, (ctot, 96), str(ctx.opt("gesamt_text", "GESAMT")), font, 16, 88, fill=ctx.grau, anchor="mm")
    medal = {1: ctx.gold, 2: ctx.color("silber", (200, 205, 215)), 3: ctx.color("bronze", (205, 127, 50))}
    mtext = ctx.color("medaille_schrift", (20, 20, 20))
    for z in Z:
        y = HEAD + z["yi"] * RH
        a8 = int(255 * z["k"])
        sl = (1 - z["k"]) * 120
        bg = _band(ctx, hg, (20, 18, 24), (34 if z["cur"] else 12) * z["k"], 245)
        d.rounded_rectangle([24 + sl, y + 5, W - 24 + sl, y + RH - 5], 16, fill=bg)
        mc = medal.get(z["rank"])
        if mc:
            d.ellipse([46 + sl, y + 17, 90 + sl, y + 61], fill=mc + (a8,))
            d.text((68 + sl, y + 39), str(z["rank"]), font=font(26), fill=mtext + (a8,), anchor="mm")
        else:
            d.text((68 + sl, y + 39), str(z["rank"]), font=font(26), fill=ctx.grau + (a8,), anchor="mm")
        draw_fit(d, (118 + sl, y + 39), z["name"], font, 38, cols[0] - 45 - 12 - 118,
                 fill=mix(ctx.text, ctx.gold, z["flip"]) + (a8,), anchor="lm")
        for i, w in enumerate(P):
            pop = z["pop"][w]
            fz = int(34 + 14 * pop)
            draw_fit(d, (cols[i] + sl, y + 39), _pts(z["pkt"][w]), font, fz, 88 * fz / 34,
                     fill=mix(ctx.text, ctx.akzent, pop) + (a8,), anchor="mm", ellipsis=False)
        d.rounded_rectangle([ctot - 44 + sl, y + 14, ctot + 44 + sl, y + RH - 14], 12, fill=(mc or ctx.akzent) + (a8,))
        draw_fit(d, (ctot + sl, y + 39), z["tot_s"], font, 36, 78, fill=mtext + (a8,), anchor="mm", ellipsis=False)
    sc = 0.92 + 0.08 * ease(alpha)
    L = L.resize((int(W * sc), int(H * sc)), Image.LANCZOS)
    ctx.place(img, fade(L, alpha), ((ctx.W - L.width) // 2, (ctx.H - L.height) // 2 - 30), "cc")


# ------------------------------------------------------------ 4 Sport
def sport(img, ctx: Ctx, t, alpha):
    Z = ctx.tl.zeilen(t)
    if not Z:
        return
    P = ctx.persons
    n = len(P)
    ext = (n - 2) * 50
    RH, SK = 52, 14
    W = 560 + ext
    H = 64 + len(Z) * (RH + 6)
    L = Image.new("RGBA", (W + 60, H + 20), (0, 0, 0, 0))
    d = ImageDraw.Draw(L)

    def para(x0, y0, x1, y1, fill):
        d.polygon([(x0 + SK, y0), (x1 + SK, y0), (x1 - SK, y1), (x0 - SK, y1)], fill=fill)

    dunkel = ctx.color("dunkle_schrift", (15, 15, 15))
    namefeld = ctx.color("name_feld", (245, 245, 245))
    pktfeld = ctx.color("punkte_feld", (18, 18, 20))
    pktfarbe = ctx.color("punkte_farbe", (190, 190, 195))
    hell = ctx.color("helle_schrift", (255, 255, 255))
    para(20, 0, 300, 46, ctx.akzent + (255,))
    d.text((40, 23), str(ctx.opt("ueberschrift", "RANGLISTE")), font=font(24), fill=dunkel, anchor="lm")
    cols = [W - 100 - (n - 1 - i) * 50 for i in range(n)]
    for i, w in enumerate(P):
        draw_fit(d, (cols[i], 30), ctx.names[w], font, 18, 47, fill=hell + (200,), anchor="mm")
    box_l = W - 184 - ext
    for idx, z in enumerate(Z):
        st = ease(alpha * 1.6 - idx * 0.08) if alpha < 1 else 1
        k = z["k"] * st
        if k <= 0:
            continue
        sl = (1 - k) * 300
        y = 60 + z["yi"] * (RH + 6)
        a8 = int(255 * k)
        para(20 + sl, y, 78 + sl, y + RH, (ctx.gold if z["rank"] == 1 else ctx.akzent) + (a8,))
        d.text((49 + sl, y + RH / 2), str(z["rank"]), font=font(28), fill=dunkel + (a8,), anchor="mm")
        para(84 + sl, y, box_l - 6 + sl, y + RH, mix(namefeld, ctx.gold, z["flip"]) + (int(a8 * 0.95),))
        if z["cur"]:
            para(84 + sl, y + RH - 6, box_l - 6 + sl, y + RH, ctx.akzent + (a8,))
        draw_fit(d, (104 + sl, y + RH / 2), z["name"].upper(), font, 26, box_l - 6 - SK - 10 - 104,
                 fill=dunkel + (a8,), anchor="lm")
        para(box_l + sl, y, W - 4 + sl, y + RH, pktfeld + (int(a8 * 0.92),))
        for i, w in enumerate(P):
            pop = z["pop"][w]
            fz = int(24 + 10 * pop)
            draw_fit(d, (cols[i] + sl, y + RH / 2), _pts(z["pkt"][w]), font, fz, 44 * fz / 24,
                     fill=mix(pktfarbe, ctx.akzent, pop) + (a8,), anchor="mm", ellipsis=False)
        draw_fit(d, (W - 36 + sl, y + RH / 2), z["tot_s"], font, 32, 56,
                 fill=(ctx.gold if z["rank"] == 1 else hell) + (a8,), anchor="mm", ellipsis=False)
    ctx.place(img, fade(L, min(1, alpha * 3)), (ctx.W - W - 70, 120), "tr")


# ------------------------------------------------------------ 5 Säulen
def _star(d, cx, cy, r, fill):
    pts = []
    for i in range(10):
        rr = r if i % 2 == 0 else r * 0.45
        a = -math.pi / 2 + i * math.pi / 5
        pts.append((cx + rr * math.cos(a), cy + rr * math.sin(a)))
    d.polygon(pts, fill=fill)


def saeulen(img, ctx: Ctx, t, alpha):
    Z = ctx.tl.zeilen(t)
    if not Z:
        return
    P = ctx.persons
    n = len(P)
    CW, GAP, MAXH = 74, 12, 250
    npr = len(ctx.tl.products)
    W = npr * (CW + GAP) + 40
    H = MAXH + 170
    L = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(L)
    titel_c = ctx.color("ueberschrift_farbe", (110, 70, 40))
    zahlen_c = ctx.color("zahlen", (60, 35, 20))
    d.rounded_rectangle([0, 0, W, H], 22, fill=ctx.color("tabelle_hg", (250, 244, 235)) + (ctx.alpha(238),))
    base = H - 64
    colors = person_colors(n, [ctx.color("farbe_p1", (122, 74, 42)),       # Kaffee / Milchkaffee
                               ctx.color("farbe_p2", (205, 150, 95))])
    lx0 = W - 110 - (n - 1) * 90
    draw_fit(d, (24, 30), ctx.title, font, 22, lx0 - 12 - 24, fill=titel_c, anchor="lm")
    for i, w in enumerate(P):
        lx = W - 110 - (n - 1 - i) * 90
        d.rounded_rectangle([lx, 23, lx + 14, 37], 3, fill=colors[i])
        draw_fit(d, (lx + 20, 30), ctx.names[w], font, 18, 90 - 8 - 20, fill=ctx.color("beschriftung", (90, 70, 55)),
                 anchor="lm")
    d.line([20, base, W - 20, base], fill=titel_c + (90,), width=2)
    maxp = 10 * n
    for z in Z:
        x = 20 + z["yi"] * (CW + GAP)
        g = z["k"]
        a8 = int(255 * g)
        top = base
        for i, w in enumerate(P):
            v = z["pkt"][w] or 0
            h = MAXH * v / maxp * g
            if i == 0:
                d.rounded_rectangle([x, base - h, x + CW, base], 10, fill=mix(colors[i], ctx.akzent, z["pop"][w]) + (a8,))
                top = base - h
            elif h > 1:
                d.rounded_rectangle([x, top - h - 3, x + CW, top - 3], 10,
                                    fill=mix(colors[i], ctx.akzent, z["pop"][w]) + (a8,))
                top = top - h - 3
            else:
                top = top - h - 3
        if z["rank"] == 1:
            _star(d, x + CW / 2, top - 46, 13, ctx.color("stern", (230, 160, 20)) + (a8,))
        draw_fit(d, (x + CW / 2, top - 20), z["tot_s"], font, 30, CW + GAP - 2, fill=zahlen_c + (a8,), anchor="mm",
                 ellipsis=False)
        f, nm = fit_text(d, z["name"], font, 20, CW + GAP - 2, min_size=12)
        if z["cur"]:
            d.rounded_rectangle([x - 2, base + 10, x + CW + 2, base + 46], 10, fill=ctx.akzent + (a8,))
        fill = mix(zahlen_c, (180, 110, 0), z["flip"]) + (a8,) if not z["cur"] else (255, 255, 255, a8)
        d.text((x + CW / 2, base + 28), nm, font=f, fill=fill, anchor="mm")
    dy = int((1 - ease(alpha)) * 50)
    ctx.place(img, fade(L, alpha), (ctx.W - W - 50, 110), "tr", (0, dy))


STYLES = {"karte": karte, "balken": balken, "show": show, "sport": sport, "saeulen": saeulen}
