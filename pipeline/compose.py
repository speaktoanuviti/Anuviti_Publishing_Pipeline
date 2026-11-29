"""Anuviti pin composer (v2, matches Kaavya's reference pins).

Layout, top to bottom: "— leaf Anuviti —" header, big centred serif headline
with a sage swoosh, the REAL product screenshot in a white card, a sage tip
box with a bulb icon, an "includes" row with three ticks, a deep-green CTA
pill, and a footer wordmark (+ disclaimer for Money Quest).

The AI only ever makes the background. Screenshot and text are placed here.
"""
import math
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

W, H = 1000, 1500

GREEN = (11, 77, 46)          # logo green #0B4D2E
GREEN_TEXT = (36, 64, 44)     # headline green #24402C
CREAM = (251, 245, 233)       # #FBF5E9
SAGE = (143, 165, 126)        # #8FA57E
SAGE_LIGHT = (226, 233, 214)  # #E2E9D6
BRONZE = (184, 151, 90)       # #B8975A
INK = (52, 60, 54)

import os
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FONTS = os.path.join(HERE, "assets", "fonts")
SERIF = os.path.join(FONTS, "Lora-Variable.ttf")
SANS = os.path.join(FONTS, "Inter-Regular.otf")
SANS_MED = os.path.join(FONTS, "Inter-Medium.otf")


def serif(size, weight=b"Bold"):
    f = ImageFont.truetype(SERIF, size)
    try:
        f.set_variation_by_name(weight)
    except Exception:
        pass
    return f


def sans(size, medium=False):
    return ImageFont.truetype(SANS_MED if medium else SANS, size)


def wrap(draw, text, font, max_w):
    lines, cur = [], ""
    for w in text.split():
        t = (cur + " " + w).strip()
        if draw.textlength(t, font=font) <= max_w or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def rounded(img, r):
    m = Image.new("L", img.size, 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, img.size[0] - 1, img.size[1] - 1), r, fill=255)
    out = img.convert("RGBA")
    out.putalpha(m)
    return out


def _sprig(color, size_w, rotate=0, alpha=255, seed=0):
    """Draw a simple leafy sprig (no logo art)."""
    import random
    rnd = random.Random(seed)
    w, h = 300, 620
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    col = (*color, alpha)
    stem = [(w / 2 + 25 * math.sin(t / 90), h - t) for t in range(0, 560, 10)]
    d.line(stem, fill=col, width=6, joint="curve")
    for k, (x, y) in enumerate(stem[6::7]):
        side = -1 if k % 2 else 1
        L, Wd = rnd.randint(85, 120), rnd.randint(30, 42)
        leaf = Image.new("RGBA", (L * 2, Wd * 2), (0, 0, 0, 0))
        ImageDraw.Draw(leaf).ellipse((L // 2, 0, L * 2 - 4, Wd * 2 - 4), outline=col, width=5)
        ImageDraw.Draw(leaf).line((L // 2 + 6, Wd - 2, L * 2 - 10, Wd - 2), fill=col, width=3)
        leaf = leaf.rotate(side * 35 + (180 if side < 0 else 0), expand=True, resample=Image.BICUBIC)
        im.alpha_composite(leaf, (int(x - leaf.width / 2 + side * L * 0.55), int(y - leaf.height / 2)))
    hgt = int(h * size_w / w)
    im = im.resize((size_w, hgt), Image.LANCZOS)
    return im.rotate(rotate, expand=True, resample=Image.BICUBIC)


def fallback_background():
    bg = Image.new("RGBA", (W, H), (*CREAM, 255))
    d = ImageDraw.Draw(bg)
    # soft sage hill at the bottom
    hill = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(hill).ellipse((-300, 1420, 900, 1800), fill=(*SAGE_LIGHT, 255))
    ImageDraw.Draw(hill).ellipse((400, 1450, 1400, 1800), fill=(214, 224, 199, 255))
    bg.alpha_composite(hill.filter(ImageFilter.GaussianBlur(4)))
    # sprigs in corners
    bg.alpha_composite(_sprig(SAGE, 150, rotate=-15, alpha=120, seed=1), (-55, 120))
    s = _sprig(SAGE, 140, rotate=165, alpha=120, seed=2)
    bg.alpha_composite(s, (W - s.width + 55, H - s.height + 40))
    return bg


def draw_swoosh(d, cx, y, w):
    pts = []
    for i in range(61):
        t = i / 60
        x = cx - w / 2 + w * t
        yy = y + 10 * math.sin(math.pi * t) - 6 * t
        pts.append((x, yy))
    d.line(pts, fill=SAGE, width=7, joint="curve")


def draw_bulb(d, x, y, s=1.0):
    c = GREEN
    r = int(30 * s)
    d.ellipse((x - r, y - r, x + r, y + r), outline=c, width=4)
    d.rectangle((x - 13 * s, y + r - 4, x + 13 * s, y + r + 18 * s), outline=c, width=4)
    d.line((x - 10 * s, y + r + 26 * s, x + 10 * s, y + r + 26 * s), fill=c, width=4)
    # tiny heart
    hs = 9 * s
    d.polygon([(x, y + hs), (x - hs * 1.2, y - hs * 0.2), (x - hs * 0.6, y - hs), (x, y - hs * 0.4),
               (x + hs * 0.6, y - hs), (x + hs * 1.2, y - hs * 0.2)], fill=SAGE)
    for ang in (-150, -110, -70, -30):
        a = math.radians(ang)
        d.line((x + math.cos(a) * (r + 10), y + math.sin(a) * (r + 10),
                x + math.cos(a) * (r + 24), y + math.sin(a) * (r + 24)), fill=SAGE, width=4)


def draw_check(d, x, y, r=17):
    d.ellipse((x - r, y - r, x + r, y + r), fill=GREEN)
    d.line([(x - 8, y), (x - 2, y + 7), (x + 9, y - 7)], fill=CREAM, width=4, joint="curve")


def centered(d, y, text, font, fill):
    d.text(((W - d.textlength(text, font=font)) / 2, y), text, font=font, fill=fill)


def compose(screenshot_path, crop, headline, tip_title, tip_text, includes_label,
            includes, cta, out_path, disclaimer=None, background=None):
    if background is not None:
        bg = ImageOps.fit(background.convert("RGBA"), (W, H), Image.LANCZOS)
        veil = Image.new("RGBA", (W, H), (*CREAM, 120))
        bg.alpha_composite(veil)
        top = Image.new("RGBA", (W, 520), (0, 0, 0, 0))
        tp = top.load()
        for yy in range(520):
            a = int(200 * (1 - yy / 520))
            for xx in range(W):
                tp[xx, yy] = (*CREAM, a)
        bg.alpha_composite(top)
    else:
        bg = fallback_background()
    d = ImageDraw.Draw(bg)

    # header: —— sprig Anuviti ——
    hf = serif(40, b"Medium")
    label = "Anuviti"
    lw = d.textlength(label, font=hf)
    total = lw
    x0 = (W - total) / 2
    d.text((x0, 36), label, font=hf, fill=GREEN)
    d.line((150, 64, x0 - 22, 64), fill=BRONZE, width=2)
    d.line((x0 + total + 22, 64, W - 150, 64), fill=BRONZE, width=2)

    # headline
    size = 66
    while True:
        f = serif(size)
        lines = wrap(d, headline, f, W - 150)
        if len(lines) <= 3 or size <= 56:
            break
        size -= 4
    lh = int(size * 1.06)
    y = 105
    for ln in lines:
        centered(d, y, ln, f, GREEN_TEXT)
        y += lh
    draw_swoosh(d, W / 2, y + 12, 380)
    y += 48

    # bottom blocks: measure first so the screenshot gets the rest
    tip_title_f, tip_f = serif(40, b"SemiBold"), sans(29)
    tip_box_w = W - 80
    tip_text_w = tip_box_w - 190
    tip_lines = wrap(d, tip_text, tip_f, tip_text_w)
    tip_h = 28 + 50 + len(tip_lines) * 38 + 24
    inc_f, inc_lab_f = sans(27), sans(30, medium=True)
    cta_f = serif(38, b"SemiBold")
    footer_h = 56 + (36 if disclaimer else 0) + 16
    blocks_h = 26 + tip_h + 26 + 50 + 80 + 18 + 84 + 16 + footer_h
    shot_top = y + 10
    shot_max_h = H - blocks_h - shot_top - 28 - 14

    # screenshot card
    shot = Image.open(screenshot_path).convert("RGB")
    if crop:
        shot = shot.crop(crop)
    max_w = W - 120
    # show the WHOLE chosen section: fit it in the box; only if that would make
    # it narrower than 78% of the box, use 78% width and trim the bottom
    scale = min(max_w / shot.width, shot_max_h / shot.height)
    if shot.width * scale < 0.78 * max_w:
        scale = 0.78 * max_w / shot.width
        shot = shot.crop((0, 0, shot.width, int(shot_max_h / scale)))
    shot = shot.resize((int(shot.width * scale), int(shot.height * scale)), Image.LANCZOS)
    pad = 14
    card = Image.new("RGB", (shot.width + 2 * pad, shot.height + 2 * pad), (255, 255, 255))
    card.paste(shot, (pad, pad))
    cx = (W - card.width) // 2
    cy = shot_top + max(0, (shot_max_h + 28 - card.height) // 2)
    sh = Image.new("RGBA", (card.width + 80, card.height + 80), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle((40, 50, card.width + 40, card.height + 50), 24,
                                         fill=(60, 70, 50, 70))
    bg.alpha_composite(sh.filter(ImageFilter.GaussianBlur(20)), (cx - 40, cy - 40))
    bg.alpha_composite(rounded(card, 20), (cx, cy))
    d = ImageDraw.Draw(bg)
    y = shot_top + shot_max_h + 28 + 26

    # tip box
    box = Image.new("RGBA", (tip_box_w, tip_h), (*SAGE_LIGHT, 235))
    bg.alpha_composite(rounded(box, 28), (40, y))
    d = ImageDraw.Draw(bg)
    draw_bulb(d, 40 + 80, y + tip_h // 2 - 12)
    d.line((40 + 150, y + 30, 40 + 150, y + tip_h - 30), fill=GREEN, width=3)
    tx = 40 + 175
    d.text((tx, y + 24), tip_title, font=tip_title_f, fill=GREEN_TEXT)
    ty = y + 24 + 52
    for ln in tip_lines:
        d.text((tx, ty), ln, font=tip_f, fill=INK)
        ty += 38
    y += tip_h + 26

    # includes row
    centered(d, y, includes_label, inc_lab_f, GREEN_TEXT)
    y += 50
    col_w = (W - 100) / 3
    for i, item in enumerate(includes[:3]):
        x = 50 + i * col_w
        draw_check(d, x + 26, y + 30)
        lines = wrap(d, item, inc_f, col_w - 70)[:2]
        ty0 = y + 30 - len(lines) * 17 - 3
        for j, ln in enumerate(lines):
            d.text((x + 54, ty0 + j * 34), ln, font=inc_f, fill=INK)
        if i:
            d.line((x - 6, y, x - 6, y + 62), fill=SAGE, width=2)
    y += 80 + 18

    # CTA pill
    tw = d.textlength(cta, font=cta_f)
    pw, ph = int(tw + 110), 84
    px = (W - pw) // 2
    d.rounded_rectangle((px, y, px + pw, y + ph), ph // 2, fill=(70, 104, 72))
    d.text((px + 55, y + 16), cta, font=cta_f, fill=CREAM)
    y += ph + 16

    # footer
    ff = serif(36, b"Medium")
    fw = d.textlength("Anuviti", font=ff)
    centered(d, y, "Anuviti", ff, GREEN)
    d.line((W / 2 - fw / 2 - 150, y + 24, W / 2 - fw / 2 - 20, y + 24), fill=GREEN, width=2)
    d.line((W / 2 + fw / 2 + 20, y + 24, W / 2 + fw / 2 + 150, y + 24), fill=GREEN, width=2)
    if disclaimer:
        centered(d, y + 48, disclaimer, sans(23), INK)

    bg.convert("RGB").save(out_path, quality=92)
    return out_path


def compose_tip(headline, subline, illustration, tip_title, points, soft_line, out_path,
                disclaimer=None):
    """Organic Tip pin (no screenshot), modelled on the '27 tabs open' reference:
    headline, gentle subline, illustration, a reset box with 3 ticks, one soft
    product line, footer. `illustration` is a PIL image (AI) or None."""
    bg = fallback_background()
    d = ImageDraw.Draw(bg)

    # header
    hf = serif(40, b"Medium")
    lw = d.textlength("Anuviti", font=hf)
    x0 = (W - lw) / 2
    d.text((x0, 36), "Anuviti", font=hf, fill=GREEN)
    d.line((150, 64, x0 - 22, 64), fill=BRONZE, width=2)
    d.line((x0 + lw + 22, 64, W - 150, 64), fill=BRONZE, width=2)

    # headline
    size = 74
    while True:
        f = serif(size)
        lines = wrap(d, headline, f, W - 140)
        if len(lines) <= 3 or size <= 56:
            break
        size -= 4
    lh = int(size * 1.06)
    y = 100
    for ln in lines:
        centered(d, y, ln, f, GREEN_TEXT)
        y += lh
    if subline:
        sf = serif(40, b"Regular")
        y += 6
        centered(d, y, subline, sf, GREEN_TEXT)
        sw = min(d.textlength(subline, font=sf), W - 200)
        draw_swoosh(d, W / 2, y + 56, sw * 0.8)
        y += 80
    else:
        draw_swoosh(d, W / 2, y + 12, 380)
        y += 46

    # measure the bottom blocks
    pf = sans(31)
    tf = serif(42, b"SemiBold")
    box_w = W - 100
    pts = [p for p in points if p][:3]
    pt_lines = [wrap(d, p, pf, box_w - 130) for p in pts]
    box_h = 30 + 56 + sum(len(l) * 40 + 16 for l in pt_lines) + 20
    mf = sans(29, medium=True)
    m_lines = wrap(d, soft_line, mf, W - 220) if soft_line else []
    soft_h = (30 + len(m_lines) * 38 + 30) if m_lines else 0
    footer_h = 56 + (36 if disclaimer else 0) + 16
    bottom_h = 24 + box_h + (22 + soft_h if soft_h else 0) + 18 + footer_h

    # illustration panel (fills the space between headline and boxes)
    ill_top = y + 6
    ill_h = H - bottom_h - ill_top
    if illustration is not None and ill_h > 220:
        ill = ImageOps.fit(illustration.convert("RGB"), (W - 120, ill_h), Image.LANCZOS, centering=(0.5, 0.45))
        sh = Image.new("RGBA", (ill.width + 80, ill.height + 80), (0, 0, 0, 0))
        ImageDraw.Draw(sh).rounded_rectangle((40, 50, ill.width + 40, ill.height + 50), 30, fill=(60, 70, 50, 55))
        bg.alpha_composite(sh.filter(ImageFilter.GaussianBlur(18)), (60 - 40, ill_top - 40))
        bg.alpha_composite(rounded(ill, 30), (60, ill_top))
        y = ill_top + ill_h + 24
    else:
        y = ill_top + max(0, (ill_h - 0) // 2) - 10 if ill_h > 0 else ill_top
        y = min(y, H - bottom_h + 24)
    d = ImageDraw.Draw(bg)

    # reset box with ticks
    box = Image.new("RGBA", (box_w, box_h), (*SAGE_LIGHT, 240))
    bg.alpha_composite(rounded(box, 30), (50, y))
    d = ImageDraw.Draw(bg)
    centered(d, y + 24, tip_title or "Try this simple reset:", tf, GREEN_TEXT)
    ty = y + 24 + 64
    for lines_ in pt_lines:
        draw_check(d, 50 + 56, ty + 20)
        for ln in lines_:
            d.text((50 + 96, ty), ln, font=pf, fill=INK)
            ty += 40
        ty += 16
    y += box_h + 22

    # soft product line
    if m_lines:
        soft = Image.new("RGBA", (W - 160, soft_h), (*CREAM, 245))
        soft = rounded(soft, 26)
        bg.alpha_composite(soft, (80, y))
        d = ImageDraw.Draw(bg)
        d.rounded_rectangle((80, y, W - 80, y + soft_h), 26, outline=SAGE, width=2)
        my = y + 30
        for ln in m_lines:
            centered(d, my, ln, mf, GREEN_TEXT)
            my += 38
        y += soft_h + 18
    else:
        y += 4

    # footer
    ff = serif(36, b"Medium")
    fw = d.textlength("Anuviti", font=ff)
    centered(d, y, "Anuviti", ff, GREEN)
    d.line((W / 2 - fw / 2 - 150, y + 24, W / 2 - fw / 2 - 20, y + 24), fill=GREEN, width=2)
    d.line((W / 2 + fw / 2 + 20, y + 24, W / 2 + fw / 2 + 150, y + 24), fill=GREEN, width=2)
    if disclaimer:
        centered(d, y + 48, disclaimer, sans(23), INK)

    bg.convert("RGB").save(out_path, quality=92)
    return out_path
