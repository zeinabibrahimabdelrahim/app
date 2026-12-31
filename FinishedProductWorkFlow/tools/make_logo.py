"""Render src/static/logo.png (512 px) and src/static/icon.ico from the logo.svg design."""
import os

from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "src", "static")
S = 512
SS = 3  # supersampling factor
U = S * SS / 128.0


def p(x, y):
    return (x * U, y * U)


def hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def lerp(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def cubic(p0, p1, p2, p3, n=40):
    pts = []
    for i in range(n + 1):
        t = i / n
        mt = 1 - t
        x = mt ** 3 * p0[0] + 3 * mt * mt * t * p1[0] + 3 * mt * t * t * p2[0] + t ** 3 * p3[0]
        y = mt ** 3 * p0[1] + 3 * mt * mt * t * p1[1] + 3 * mt * t * t * p2[1] + t ** 3 * p3[1]
        pts.append(p(x, y))
    return pts


def stroke(draw, pts, fill, width):
    w = int(round(width * U))
    draw.line(pts, fill=fill, width=w, joint="curve")
    r = w / 2.0
    for (x, y) in (pts[0], pts[-1]):
        draw.ellipse((x - r, y - r, x + r, y + r), fill=fill)


def build():
    N = S * SS
    # --- rounded-square mask ---
    mask = Image.new("L", (N, N), 0)
    ImageDraw.Draw(mask).rounded_rectangle((4 * U, 4 * U, 124 * U, 124 * U), radius=28 * U, fill=255)

    # --- diagonal gradient background ---
    c0, c1 = hex_rgb("#2563eb"), hex_rgb("#0d9488")
    step = 4
    small = Image.new("RGB", (N // step, N // step))
    px = small.load()
    m = small.size[0] - 1
    for y in range(m + 1):
        for x in range(m + 1):
            px[x, y] = lerp(c0, c1, (x + y) / (2.0 * m))
    grad = small.resize((N, N), Image.BICUBIC)
    bg = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    bg.paste(grad, (0, 0), mask)

    # --- flask silhouette mask ---
    flask_mask = Image.new("L", (N, N), 0)
    fd = ImageDraw.Draw(flask_mask)
    fd.rounded_rectangle((53 * U, 22 * U, 75 * U, 36 * U), radius=2.5 * U, fill=255)
    fd.polygon([p(56.5, 38.5), p(71.5, 38.5), p(71.5, 51), p(91.5, 84), p(36.5, 84), p(56.5, 51)], fill=255)
    fd.ellipse((34 * U, 72 * U, 94 * U, 100 * U), fill=255)
    # trim the ellipse top corners that stick out above the cone shoulders
    fd.polygon([p(46, 72), p(82, 72), p(91.5, 84), p(36.5, 84)], fill=0)
    fd.polygon([p(56.5, 38.5), p(71.5, 38.5), p(71.5, 51), p(91.5, 84), p(36.5, 84), p(56.5, 51)], fill=255)

    # --- liquid gradient clipped to flask below y = 79 ---
    l0, l1 = hex_rgb("#5eead4"), hex_rgb("#14b8a6")
    liq = Image.new("RGB", (N, N))
    lp = liq.load()
    y_top, y_bot = 79 * U, 100 * U
    for y in range(N):
        t = min(1.0, max(0.0, (y - y_top) / (y_bot - y_top)))
        col = lerp(l0, l1, t)
        for x in range(N):
            lp[x, y] = col
    liq_mask = Image.new("L", (N, N), 0)
    lm = liq_mask.load()
    fm = flask_mask.load()
    y_cut = int(79 * U)
    for y in range(y_cut, N):
        for x in range(N):
            if fm[x, y]:
                lm[x, y] = fm[x, y]

    # --- compose ---
    layer = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    # white flask with soft shadow
    shadow = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    shadow.paste((15, 23, 42, 70), (0, 0), flask_mask)
    from PIL import ImageFilter
    shadow = shadow.filter(ImageFilter.GaussianBlur(2.2 * U))
    layer.alpha_composite(shadow, (int(0.8 * U), int(1.6 * U)))
    white = Image.new("RGBA", (N, N), (255, 255, 255, 255))
    layer.paste(white, (0, 0), flask_mask)
    layer.paste(liq, (0, 0), liq_mask)

    d = ImageDraw.Draw(layer)
    # highlight arcs
    hl = (255, 255, 255, 120)
    stroke(d, cubic((30, 34), (34, 26), (41, 21), (50, 19)), hl, 5)
    stroke(d, cubic((98, 34), (102, 42), (103, 51), (100, 60)), hl, 5)
    # check mark
    stroke(d, [p(51, 72), p(60, 81), p(78.5, 60.5)], (15, 118, 110, 255), 7.5)

    out = bg.copy()
    out.alpha_composite(layer)
    return out.resize((S, S), Image.LANCZOS)


def main():
    img = build()
    png_path = os.path.join(STATIC, "logo.png")
    img.save(png_path, "PNG")
    ico_path = os.path.join(STATIC, "icon.ico")
    sizes = [(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (24, 24), (16, 16)]
    img.save(ico_path, "ICO", sizes=sizes)
    # small png for any consumer that wants a compact version
    img.resize((128, 128), Image.LANCZOS).save(os.path.join(STATIC, "logo_small.png"), "PNG")
    print("wrote", png_path, ico_path)


if __name__ == "__main__":
    main()
