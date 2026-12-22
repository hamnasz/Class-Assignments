"""python render.py still NAME SECONDS OUT.png | python render.py video NAME..."""
import json, os, subprocess, sys
import cairocffi as cairo
from kit import *; import scenes
T = json.load(open("times.json")); TAIL = {"close": 210}
def balance(k, txt):
    ls = k.wrap(txt, 33, 1500)
    if len(ls) == 2:
        for mw in range(700, 1500, 40):
            b = k.wrap(txt, 33, mw)
            if len(b) == 2: return b
    return ls
def chunks(cues, k):
    """caption pieces of at most two lines: (start, end, [lines])"""
    out = []
    for a, b, txt in cues:
        ls = balance(k, txt); n = 0; tot = len(txt)
        for i in range(0, len(ls), 2):
            p = ls[i:i+2]; m = len(" ".join(p)); out.append((a+(b-a)*n/tot, a+(b-a)*min(1, (n+m+1)/tot)+(.25 if i+2 >= len(ls) else 0), p)); n += m+1
    return out
def frame(k, name, t, cap):
    k.c.set_operator(cairo.OPERATOR_SOURCE); k.col(WHITE); k.c.paint(); k.c.set_operator(cairo.OPERATOR_OVER)
    scenes.ALL[name](k, t, [c[0] for c in T[name]["cues"]])
    for a, b, ls in cap:
        if a <= t < b:
            w = max(k.width(l, 33) for l in ls)+60; h = 26+46*len(ls); y = 1062-h; k.box(960-w/2, y, w, h, "#1B222E", None, 14, .9); k.lines(960, y+46, ls, 33, WHITE, False, "c", 1, 1.39)
def main():
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H); k = K(s)
    if sys.argv[1] == "still": frame(k, sys.argv[2], float(sys.argv[3]), chunks(T[sys.argv[2]]["cues"], k)); s.write_to_png(sys.argv[4]); return
    os.makedirs("seg", exist_ok=True)
    for name in sys.argv[2:]:
        cap = chunks(T[name]["cues"], k); n = T[name]["frames"]+TAIL.get(name, 0); tmp = f"seg/{name}.tmp.mp4"
        p = subprocess.Popen(f"ffmpeg -v error -y -f rawvideo -pix_fmt bgra -s {W}x{H} -r 30 -i - -c:v libx264 -preset veryfast -crf 21 -pix_fmt yuv420p -threads 1 {tmp}".split(), stdin=subprocess.PIPE)
        for f in range(n): frame(k, name, f/30, cap); s.flush(); p.stdin.write(bytes(s.get_data()))
        p.stdin.close(); assert p.wait() == 0; os.replace(tmp, f"seg/{name}.mp4"); print(name, n, flush=True)
if __name__ == "__main__": main()
