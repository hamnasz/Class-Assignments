"""Small drawing kit on top of cairo, shared by the documentary and the report figures."""
import math
import cairocffi as cairo
W, H = 1920, 1080
RED, NAVY, BLUE, GREY, AMBER, GREEN = "#D32A2A", "#2E3A4F", "#2B62A8", "#A7AEB8", "#D98A00", "#1F8A70"
INK, SOFT, PALE, ROSE, SKY, MINT, WHITE = "#262626", "#5F6670", "#F1F3F6", "#FBECEC", "#E4ECF6", "#E3F2EE", "#FFFFFF"

def rgb(c): return tuple(int(c[i:i+2], 16)/255 for i in (1, 3, 5))
def mix(a, b, k):
    a, b = rgb(a), rgb(b); return "#" + "".join(f"{round(255*(x+(y-x)*k)):02x}" for x, y in zip(a, b))
def ease(x): x = max(0., min(1., x)); return x*x*(3-2*x)
def ap(t, t0, d=.6): return ease((t-t0)/d)
def lerp(a, b, k): return a+(b-a)*k

class K:
    def __init__(s, surf): s.c = cairo.Context(surf); s.c.set_line_cap(cairo.LINE_CAP_ROUND); s.c.set_line_join(cairo.LINE_JOIN_ROUND)
    def col(s, c, a=1): s.c.set_source_rgba(*rgb(c), a)
    def width(s, txt, size, bold=False):
        s.c.select_font_face("Inter", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL); s.c.set_font_size(size); return s.c.text_extents(txt)[4]
    def text(s, x, y, txt, size=32, c=INK, bold=False, al="l", a=1):
        if a <= 0: return
        w = s.width(txt, size, bold); s.col(c, a); s.c.move_to(x-(w/2 if al == "c" else w if al == "r" else 0), y); s.c.show_text(txt)
    def lines(s, x, y, ls, size=32, c=INK, bold=False, al="l", a=1, lh=1.35):
        for i, l in enumerate(ls): s.text(x, y+i*size*lh, l, size, c, bold, al, a)
    def wrap(s, txt, size, mw, bold=False):
        out, cur = [], ""
        for w in txt.split():
            if s.width((cur+" "+w).strip(), size, bold) > mw: out.append(cur); cur = w
            else: cur = (cur+" "+w).strip()
        return out+[cur]
    def rr(s, x, y, w, h, r=18):
        r = min(r, w/2, h/2); c = s.c; c.new_sub_path(); p = math.pi
        c.arc(x+w-r, y+r, r, -p/2, 0); c.arc(x+w-r, y+h-r, r, 0, p/2); c.arc(x+r, y+h-r, r, p/2, p); c.arc(x+r, y+r, r, p, 1.5*p); c.close_path()
    def box(s, x, y, w, h, fill=PALE, stroke=None, r=18, a=1, lw=3, dash=None):
        if a <= 0 or w <= 0 or h <= 0: return
        s.rr(x, y, w, h, r)
        if fill: s.col(fill, a); s.c.fill_preserve()
        if stroke: s.col(stroke, a); s.c.set_line_width(lw); s.c.set_dash(dash or []); s.c.stroke(); s.c.set_dash([])
        s.c.new_path()
    def label(s, x, y, w, h, txt, sub=None, fill=NAVY, c=WHITE, size=32, a=1, stroke=None, subsize=None, r=18):
        s.box(x, y, w, h, fill, stroke, r, a); cy = y+h/2; ss = subsize or size*.78
        if sub: s.text(x+w/2, cy-size*.12, txt, size, c, True, "c", a); s.text(x+w/2, cy+ss*1.15, sub, ss, c, False, "c", a)
        else: s.text(x+w/2, cy+size*.36, txt, size, c, True, "c", a)
    def dot(s, x, y, r=9, c=BLUE, a=1): 
        if a > 0: s.c.new_path(); s.c.arc(x, y, r, 0, 2*math.pi); s.col(c, a); s.c.fill()
    def line(s, pts, c=GREY, lw=4, a=1, dash=None):
        if a <= 0 or len(pts) < 2: return
        s.c.new_path(); s.c.move_to(*pts[0]); [s.c.line_to(*p) for p in pts[1:]]; s.col(c, a); s.c.set_line_width(lw); s.c.set_dash(dash or []); s.c.stroke(); s.c.set_dash([])
    def arrow(s, x0, y0, x1, y1, c=GREY, lw=4, a=1, k=1, dash=None):
        if a <= 0 or k <= .02: return
        x1, y1 = lerp(x0, x1, k), lerp(y0, y1, k); an = math.atan2(y1-y0, x1-x0); h = 17
        s.line([(x0, y0), (x1-h*.7*math.cos(an), y1-h*.7*math.sin(an))], c, lw, a, dash); s.c.new_path(); s.c.move_to(x1, y1)
        for d in (.45, -.45): s.c.line_to(x1-h*math.cos(an+d), y1-h*math.sin(an+d))
        s.c.close_path(); s.col(c, a); s.c.fill()
    def cross(s, x, y, r=26, c=RED, lw=9, a=1): s.line([(x-r, y-r), (x+r, y+r)], c, lw, a); s.line([(x+r, y-r), (x-r, y+r)], c, lw, a)
    def tick(s, x, y, r=18, c=GREEN, lw=7, a=1): s.line([(x-r, y), (x-r*.25, y+r*.7), (x+r, y-r*.7)], c, lw, a)
    def server(s, x, y, w=150, h=110, c=NAVY, a=1, load=0, lc=BLUE):
        s.box(x, y, w, h, c, None, 14, a)
        for i in range(3):
            yy = y+h*(.16+.27*i); s.box(x+w*.1, yy, w*.62, h*.15, mix(c, WHITE, .22), None, 5, a); k = max(0, min(1, load*3-i))
            s.box(x+w*.1, yy, w*.62*k, h*.15, lc, None, 5, a); s.dot(x+w*.85, yy+h*.075, h*.045, mix(c, WHITE, .6), a)
    def cyl(s, x, y, w, h, c=NAVY, a=1):
        if a <= 0: return
        if a < 1: s.c.push_group(); s.cyl(x, y, w, h, c, 1); s.c.pop_group_to_source(); s.c.paint_with_alpha(a); return
        e = w*.16
        def ell(cy): s.c.save(); s.c.translate(x+w/2, cy); s.c.scale(w/2, e); s.c.arc(0, 0, 1, 0, 2*math.pi); s.c.restore()
        s.col(c, a); s.c.new_path(); ell(y+h-e); s.c.fill(); s.c.rectangle(x, y+e, w, h-2*e); s.c.fill(); s.col(mix(c, WHITE, .3), a); ell(y+e); s.c.fill()
    def cloud(s, x, y, w, h, fill=SKY, stroke=BLUE, a=1):
        if a <= 0: return
        c = s.c; c.push_group()
        for grow, colr in ((3, stroke), (-1, fill)):
            s.col(colr)
            for (cx, cy, r) in ((.24, .62, .24), (.45, .40, .32), (.70, .50, .27), (.84, .68, .18)): c.new_path(); c.arc(x+cx*w, y+cy*h, r*h*1.1+grow, 0, 2*math.pi); c.fill()
            s.rr(x+.10*w-grow, y+.55*h-grow, .84*w+2*grow, .42*h+2*grow, .2*h); c.fill()
        c.pop_group_to_source(); c.paint_with_alpha(a)
    def person(s, x, y, r=16, c=NAVY, a=1):
        s.dot(x, y-r*1.1, r*.75, c, a); s.c.new_path(); s.c.arc(x, y+r*1.25, r*1.2, math.pi, 0); s.c.close_path(); s.col(c, a); s.c.fill()
    def area(s, xs, ys, base, c, a=.25):
        s.c.new_path(); s.c.move_to(xs[0], base); [s.c.line_to(x, y) for x, y in zip(xs, ys)]; s.c.line_to(xs[-1], base); s.c.close_path(); s.col(c, a); s.c.fill()
