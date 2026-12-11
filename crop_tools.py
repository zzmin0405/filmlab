import math

FULL = (0., 0., 1., 1.)


def clean_crop(box):
    """Read saved normalized coordinates without trusting old state files."""
    try:
        l, t, r, b = map(float, box)
        if all(math.isfinite(v) and 0 <= v <= 1 for v in (l, t, r, b)) and r-l >= .01 and b-t >= .01:
            return l, t, r, b
    except (TypeError, ValueError, OverflowError):
        pass
    return FULL


def crop_pixels(size, box, ratio=None):
    w, h = size
    l, t, r, b = clean_crop(box)
    x, y = min(w-1, round(l*w)), min(h-1, round(t*h))
    a, z = min(w, max(x+1, round(r*w))), min(h, max(y+1, round(b*h)))
    if ratio:
        rw, rh = ratio
        units = min((a-x)//rw, (z-y)//rh)
        if units:
            x, y = x+(a-x-rw*units)//2, y+(z-y-rh*units)//2
            a, z = x+rw*units, y+rh*units
    return x, y, a, z


def centered(aspect):
    w, h = min(1., aspect), min(1., 1/aspect)
    return (1-w)/2, (1-h)/2, (1+w)/2, (1+h)/2


def move(box, dx, dy):
    l, t, r, b = box
    dx, dy = max(-l, min(1-r, dx)), max(-t, min(1-b, dy))
    return tuple(round(v, 9) for v in (l+dx, t+dy, r+dx, b+dy))


def resize(box, corner, x, y, aspect=None):
    l, t, r, b = box
    sx, sy = corner
    ax, ay = (l if sx > 0 else r), (t if sy > 0 else b)
    xmax, ymax = (1-ax if sx > 0 else ax), (1-ay if sy > 0 else ay)
    if aspect:
        # Project the mouse onto the ratio-constrained diagonal, then clamp.
        dx, dy = (x-ax)*sx, (y-ay)*sy
        hi = min(xmax, ymax*aspect)
        lo = min(hi, max(.045, .045*aspect))
        w = max(lo, min(hi, (dx + dy/aspect)/(1 + 1/aspect**2)))
        h = w/aspect
    else:
        w, h = max(min(.045,xmax), min(xmax, (x-ax)*sx)), max(min(.045,ymax), min(ymax, (y-ay)*sy))
    bx, by = ax+sx*w, ay+sy*h
    return tuple(round(v, 9) for v in (min(ax,bx), min(ay,by), max(ax,bx), max(ay,by)))
