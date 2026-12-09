"""Stile 1-5 aus dem Prototyp: Karte, Balken, Show, Sport, Säulen."""
from __future__ import annotations

import math

from PIL import Image, ImageDraw

from .common import Ctx, ease, fade, font, format_points, mix, person_colors, sigma_font


def _pts(v):
    return format_points(v)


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
    d.text((ox + 24, oy + 38), ctx.title, font=font(22), fill=ctx.akzent, anchor="lm")
    cols = [ox + W - 120 - (n - 1 - i) * 70 for i in range(n)]
    cs = ox + W - 46
    for i, w in enumerate(P):
        d.text((cols[i], oy + 40), ctx.names[w], font=font(18), fill=ctx.grau, anchor="mm")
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
        d.text((ox + 70 + slide, y + RH / 2), z["name"], font=font(30), fill=ctx.text + (int(a8 * (0.3 + 0.7 * fa)),),
               anchor="lm")
        for i, w in enumerate(P):
            pop = z["pop"][w]
            colr = mix(ctx.text, ctx.akzent, pop)
            d.text((cols[i] + slide, y + RH / 2), _pts(z["pkt"][w]), font=font(int(30 + 10 * pop)), fill=colr + (a8,),
                   anchor="mm")
        d.text((cs + slide, y + RH / 2), z["tot_s"], font=font(34),
               fill=(ctx.gold if rank == 1 else ctx.text) + (a8,), anchor="mm")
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
    d.rounded_rectangle([0, 0, W, H], 20, fill=(10, 10, 12, 200))
    d.text((24, 22), ctx.title, font=font(22), fill=ctx.akzent)
    colors = person_colors(n, [ctx.akzent, (90, 170, 255)])
    for i, w in enumerate(P):
        lx = W - 120 - (n - 1 - i) * 90
        d.rounded_rectangle([lx, 26, lx + 14, 40], 3, fill=colors[i])
        d.text((lx + 20, 33), ctx.names[w], font=font(18), fill=ctx.grau, anchor="lm")
    BX, BW = 230, W - 230 - 70
    maxp = 10 * n
    for z in Z:
        y = HEAD + z["yi"] * RH
        a8 = int(255 * z["k"])
        if z["cur"]:
            d.rounded_rectangle([8, y + 2, W - 8, y + RH - 2], 12, fill=(255, 255, 255, int(28 * z["k"])))
        d.text((26, y + RH / 2), str(z["rank"]), font=font(26),
               fill=(ctx.gold if z["rank"] == 1 else ctx.grau) + (a8,), anchor="lm")
        d.text((60, y + RH / 2), z["name"], font=font(26), fill=mix(ctx.text, ctx.gold, z["flip"]) + (a8,), anchor="lm")
        grow = z["k"]
        d.rounded_rectangle([BX, y + 13, BX + BW, y + RH - 13], 8, fill=(255, 255, 255, 22))
        x = BX
        for i, w in enumerate(P):
            v = z["pkt"][w] or 0
            wv = BW * v / maxp * grow
            if wv > 2:
                d.rounded_rectangle([x, y + 13, x + wv, y + RH - 13], 8,
                                    fill=mix(colors[i], (255, 255, 255), z["pop"][w]) + (a8,))
            if wv > 24:
                d.text((x + wv - 10, y + RH / 2), _pts(v), font=font(18), fill=(0, 0, 0, a8),
                       anchor="rm")
            x += wv + 3
        d.text((W - 24, y + RH / 2), z["tot_s"], font=font(34),
               fill=(ctx.gold if z["rank"] == 1 else ctx.text) + (a8,), anchor="rm")
    dy = int((1 - ease(alpha)) * 40)
    ctx.place(img, fade(L, alpha), (40, ctx.H - 80 - H - 20), "bl", (0, dy))


# ------------------------------------------------------------ 3 Show
def show(img, ctx: Ctx, t, alpha):
    Z = ctx.tl.zeilen(t)
    if not Z:
        return
    dim = Image.new("RGBA", img.size, (0, 0, 0, int(110 * alpha)))
    img.alpha_composite(dim)
    P = ctx.persons
    n = len(P)
    ext = (n - 2) * 100
    W, RH, HEAD = 980 + ext, 78, 110
    H = HEAD + len(Z) * RH + 20
    L = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(L)
    d.rounded_rectangle([0, 0, W, H], 28, fill=(20, 18, 24, 245), outline=(255, 255, 255, 40), width=2)
    d.text((W / 2, 52), ctx.title, font=font(40), fill=ctx.text, anchor="mm")
    d.line([W / 2 - 60, 84, W / 2 + 60, 84], fill=ctx.akzent, width=4)
    cols = [W - 190 - (n - 1 - i) * 100 for i in range(n)]
    ctot = W - 70
    for i, w in enumerate(P):
        d.text((cols[i], 96), ctx.names[w], font=font(16), fill=ctx.grau, anchor="mm")
    d.text((ctot, 96), str(ctx.opt("gesamt_text", "GESAMT")), font=font(16), fill=ctx.grau, anchor="mm")
    medal = {1: (255, 196, 61), 2: (200, 205, 215), 3: (205, 127, 50)}
    for z in Z:
        y = HEAD + z["yi"] * RH
        a8 = int(255 * z["k"])
        sl = (1 - z["k"]) * 120
        bg = (255, 255, 255, int((34 if z["cur"] else 12) * z["k"]))
        d.rounded_rectangle([24 + sl, y + 5, W - 24 + sl, y + RH - 5], 16, fill=bg)
        mc = medal.get(z["rank"])
        if mc:
            d.ellipse([46 + sl, y + 17, 90 + sl, y + 61], fill=mc + (a8,))
            d.text((68 + sl, y + 39), str(z["rank"]), font=font(26), fill=(20, 20, 20, a8), anchor="mm")
        else:
            d.text((68 + sl, y + 39), str(z["rank"]), font=font(26), fill=ctx.grau + (a8,), anchor="mm")
        d.text((118 + sl, y + 39), z["name"], font=font(38), fill=mix(ctx.text, ctx.gold, z["flip"]) + (a8,), anchor="lm")
        for i, w in enumerate(P):
            pop = z["pop"][w]
            d.text((cols[i] + sl, y + 39), _pts(z["pkt"][w]), font=font(int(34 + 14 * pop)),
                   fill=mix(ctx.text, ctx.akzent, pop) + (a8,), anchor="mm")
        d.rounded_rectangle([ctot - 44 + sl, y + 14, ctot + 44 + sl, y + RH - 14], 12, fill=(mc or ctx.akzent) + (a8,))
        d.text((ctot + sl, y + 39), z["tot_s"], font=font(36), fill=(20, 20, 20, a8), anchor="mm")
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

    para(20, 0, 300, 46, ctx.akzent + (255,))
    d.text((40, 23), str(ctx.opt("ueberschrift", "RANGLISTE")), font=font(24), fill=(15, 15, 15), anchor="lm")
    cols = [W - 100 - (n - 1 - i) * 50 for i in range(n)]
    for i, w in enumerate(P):
        d.text((cols[i], 30), ctx.names[w], font=font(18), fill=(255, 255, 255, 200), anchor="mm")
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
        d.text((49 + sl, y + RH / 2), str(z["rank"]), font=font(28), fill=(15, 15, 15, a8), anchor="mm")
        para(84 + sl, y, box_l - 6 + sl, y + RH, mix((245, 245, 245), ctx.gold, z["flip"]) + (int(a8 * 0.95),))
        if z["cur"]:
            para(84 + sl, y + RH - 6, box_l - 6 + sl, y + RH, ctx.akzent + (a8,))
        d.text((104 + sl, y + RH / 2), z["name"].upper(), font=font(26), fill=(15, 15, 15, a8), anchor="lm")
        para(box_l + sl, y, W - 4 + sl, y + RH, (18, 18, 20, int(a8 * 0.92)))
        for i, w in enumerate(P):
            pop = z["pop"][w]
            d.text((cols[i] + sl, y + RH / 2), _pts(z["pkt"][w]), font=font(int(24 + 10 * pop)),
                   fill=mix((190, 190, 195), ctx.akzent, pop) + (a8,), anchor="mm")
        d.text((W - 36 + sl, y + RH / 2), z["tot_s"], font=font(32),
               fill=(ctx.gold if z["rank"] == 1 else (255, 255, 255)) + (a8,), anchor="mm")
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
    d.rounded_rectangle([0, 0, W, H], 22, fill=(250, 244, 235, 238))
    d.text((24, 30), ctx.title, font=font(22), fill=(110, 70, 40), anchor="lm")
    base = H - 64
    colors = person_colors(n, [(122, 74, 42), (205, 150, 95)])   # Kaffee / Milchkaffee
    for i, w in enumerate(P):
        lx = W - 110 - (n - 1 - i) * 90
        d.rounded_rectangle([lx, 23, lx + 14, 37], 3, fill=colors[i])
        d.text((lx + 20, 30), ctx.names[w], font=font(18), fill=(90, 70, 55), anchor="lm")
    d.line([20, base, W - 20, base], fill=(110, 70, 40, 90), width=2)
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
            _star(d, x + CW / 2, top - 46, 13, (230, 160, 20, a8))
        d.text((x + CW / 2, top - 20), z["tot_s"], font=font(30), fill=(60, 35, 20, a8), anchor="mm")
        nm = z["name"]
        f = font(20)
        while d.textlength(nm, font=f) > CW + GAP - 2 and f.size > 12:
            f = font(f.size - 1)
        if z["cur"]:
            d.rounded_rectangle([x - 2, base + 10, x + CW + 2, base + 46], 10, fill=ctx.akzent + (a8,))
        fill = mix((60, 35, 20), (180, 110, 0), z["flip"]) + (a8,) if not z["cur"] else (255, 255, 255, a8)
        d.text((x + CW / 2, base + 28), nm, font=f, fill=fill, anchor="mm")
    dy = int((1 - ease(alpha)) * 50)
    ctx.place(img, fade(L, alpha), (ctx.W - W - 50, 110), "tr", (0, dy))


STYLES = {"karte": karte, "balken": balken, "show": show, "sport": sport, "saeulen": saeulen}
