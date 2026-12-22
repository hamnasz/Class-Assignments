"""The scenes of the documentary. Each function draws one moment t (seconds) of a scene.
c[i] is the time at which narration line i begins. Numbers come from results.json."""
import json, math, os, random, sys
from pathlib import Path
from kit import *
LAB = Path(os.environ.get("LAB", Path(__file__).resolve().parents[1])); sys.path.insert(0, str(LAB))
R = json.load(open(LAB/"results/results.json"))
from patterns.p2_resource_pooling import DEMAND
SC = {"LMS": RED, "Admission": BLUE, "SIS": AMBER, "Library": GREEN}
FULL = {"LMS": "Learning management", "Admission": "Admission portal", "SIS": "Student records", "Library": "Digital library"}

def head(k, n, title, a=1):
    k.box(90, 62, 200, 48, RED, None, 24, a); k.text(190, 95, f"PATTERN {n}", 25, WHITE, True, "c", a); k.text(312, 101, title, 44, NAVY, True, "l", a)
def plain(k, title, a=1): k.text(90, 105, title, 48, NAVY, True, "l", a)

def flow(k, t, pts, speed=420, gap=90, c=BLUE, r=8, a=1, seed=0):
    segs = [math.dist(p, q) for p, q in zip(pts, pts[1:])]; L = sum(segs); d = (t*speed+seed*37) % gap
    while d < L:
        e = d
        for (p, q), s in zip(zip(pts, pts[1:]), segs):
            if e <= s: k.dot(lerp(p[0], q[0], e/s), lerp(p[1], q[1], e/s), r, c, a*min(1, d/40, (L-d)/40+.05)); break
            e -= s
        d += gap

def title(k, t, c):
    u = ap(t, c[2]-.2, .8); a = 1-u
    if a > 0:
        k.box(360, 190, 1200, 640, WHITE, "#C9CDD3", 24, a, 4); k.box(360, 190, 1200, 76, NAVY, None, 24, a); k.box(360, 230, 1200, 36, NAVY, None, 0, a)
        for i in range(3): k.dot(402+i*34, 228, 9, mix(NAVY, WHITE, .55), a)
        k.text(960, 238, "admissions.university.example", 24, WHITE, False, "c", a)
        k.text(960, 380, "Online Admission Form", 52, NAVY, True, "c", a)
        sec = int(t*47); k.text(960, 520, "Closes in", 32, SOFT, False, "c", a); rem = 9000-sec
        k.text(960, 640, f"{rem//3600:02d}:{rem//60%60:02d}:{rem%60:02d}", 110, RED, True, "c", a)
        b = ap(t, c[1]+.2); n = int(4800*ease((t-c[1])/6)) if t > c[1] else 14
        k.text(960, 750, f"{max(14, n):,} applicants on the page", 34, INK, False, "c", a)
        rnd = random.Random(4)
        for i in range(150):
            s0 = c[1]+rnd.random()*6; side = rnd.choice((0, 1)); y = rnd.uniform(200, 840); x0 = -30 if side == 0 else 1950; x1 = 335 if side == 0 else 1585
            q = (t-s0)/1.6
            if 0 < q < 1: k.person(lerp(x0, x1, ease(q)), y, 13, BLUE, a*min(1, (1-q)*5))
    if u > 0:
        k.box(0, 0, W, H, RED, None, 0, u); k.text(960, 330, "COMPLEX COMPUTING PROBLEM  ·  SE-415 CLOUD COMPUTING", 28, WHITE, True, "c", u)
        k.text(960, 480, "Cloud Architecture", 112, WHITE, True, "c", u); k.text(960, 610, "in Action", 112, WHITE, True, "c", u)
        k.text(960, 730, "Boys Group 1  ·  The University of Faisalabad", 36, WHITE, False, "c", u)

def problem(k, t, c):
    plain(k, "Four services, four rhythms"); order = [("Admission", 1), ("LMS", 2), ("SIS", 3), ("Library", 4)]
    note = {"Admission": "Explodes on deadline day", "LMS": "Busy in class hours", "SIS": "Private and always correct", "Library": "Heavy work at night"}
    for i, (s, q) in enumerate(order):
        x, y = 90+(i % 2)*885, 160+(i//2)*385; a = .28+.72*ap(t, c[q]) if t < c[q]+1 else 1; k.box(x, y, 855, 360, PALE, None, 24, ap(t, .2+i*.15))
        aa = min(a, ap(t, .2+i*.15)); k.text(x+36, y+62, FULL[s], 38, INK, True, "l", aa); k.text(x+36, y+106, note[s], 29, SOFT, False, "l", aa)
        d = DEMAND[s]; g = ap(t, c[q], 1.4)
        for h, v in enumerate(d): hh = 190*v/80*g; k.box(x+36+h*32.6, y+322-hh, 25, hh, SC[s], None, 4, aa)
        k.text(x+36, y+350, "00:00", 21, SOFT, False, "l", aa); k.text(x+36+24*32.6, y+350, "23:00", 21, SOFT, False, "r", aa)
        f = ap(t, c[5]+3.0, 1.0)
        if f: yy = y+322-190*36/80; k.line([(x+36, yy), (x+36+782*f, yy)], INK, 4, 1, [14, 10]); k.text(x+819, y+62, "fixed servers", 26, INK, False, "r", f)

SX, SY = 1180, [180, 365, 550, 735]
def p1(k, t, c, crash=None, retry=True):
    crash = crash or c[3]+.8; head(k, 1, "Workload distribution"); down = t > crash; lb = ap(t, c[1]); seen = t > crash+1.0
    for i in range(12): k.person(150+(i % 3)*62, 330+(i//3)*110, 20, NAVY, ap(t, .2+i*.05))
    k.text(212, 800, "Applicants", 32, INK, True, "c", ap(t, .4))
    if lb < 1: flow(k, t, [(330, 520), (SX-20, SY[0]+70)], a=(1-lb)*ap(t, .6)); 
    k.label(600, 430, 300, 170, "Load balancer", "shares and checks", RED, a=lb, size=34)
    if lb: flow(k, t, [(330, 515), (590, 515)], a=lb)
    for i, y in enumerate(SY):
        a = 1 if i == 0 else lb; a *= ap(t, .5) if i == 0 else 1; dead = down and i == 2
        k.server(SX, y, 200, 140, GREY if dead else NAVY, a, .92 if i == 0 and lb < .5 else (.0 if dead else .45)); k.text(SX+230, y+66, f"Server {i+1}", 32, INK, True, "l", a)
        if dead: k.cross(SX+100, y+70, 44, RED, 12, ap(t, crash, .3))
        st = "crashed" if dead else "healthy"; k.text(SX+230, y+108, st if t > c[2] or dead else "", 29, RED if dead else GREEN, False, "l", lb)
        if lb and not (dead and seen):
            flow(k, t, [(910, 515), (SX-15, y+70)], c=RED if dead else BLUE, a=lb, seed=i, gap=130 if not down else 100)
        if t > c[2] and not dead:
            p = ((t-c[2])*.7+i*.25) % 1; k.line([(lerp(SX-15, 905, p), lerp(y+70, 515, p)-14), (lerp(SX-15, 905, max(0, p-.06)), lerp(y+70, 515, max(0, p-.06))-14)], GREEN, 7, .9)
    r = ap(t, crash+1.6); k.label(540, 700, 420, 92, "Retry on another server", None, SKY, NAVY, 31, r, BLUE)
    if r: k.arrow(750, 695, 750, 612, BLUE, 5, r)

def p1lab(k, t, c):
    head(k, 1, "We crashed a real server"); D = R["p1"]
    k.text(90, 190, "1,200 requests, 4 servers, one crash after 400 requests", 36, SOFT, False, "l", ap(t, .3))
    for i in range(4):
        dead = i == 3 and t > c[0]+4.2; k.server(1180+i*165, 142, 130, 92, GREY if dead else NAVY, ap(t, .3+i*.1), 0 if dead else .6)
        if dead: k.cross(1180+i*165+65, 188, 30, RED, 10, ap(t, c[0]+4.2, .3))
    rows = [("No health checks", D["crash_no_checks"]["failed"], 1, GREY), ("Health checks", D["crash_checks_only"]["failed"], 2, GREY), ("Health checks + retry", D["crash_checks_retry"]["failed"], 3, BLUE)]
    for i, (n, v, q, col) in enumerate(rows):
        y = 330+i*190; a = ap(t, c[q]); g = ap(t, c[q]+.3, 1.5); k.text(90, y+72, n, 40, INK, True, "l", a); w = 900*v/200*g
        k.box(620, y+10, w, 100, col, None, 10, a); k.text(650+w, y+82, f"{round(v*g)}", 64, INK, True, "l", a)
        if i == 0: k.text(780+w, y+76, "failed", 34, SOFT, False, "l", a)
        if v == 0: k.tick(760, y+58, 32, GREEN, 11, ap(t, c[q]+.8))

def p2(k, t, c):
    head(k, 2, "Resource pooling"); A = R["p2"]["pooling"]; N = R["p2"]["noisy_neighbour"]
    s1 = 1-ap(t, c[2]-.3, .6); s2 = ap(t, c[2]-.1)*(1-ap(t, c[4]-.4, .5)); s3 = ap(t, c[4])
    if s1 > 0:
        for i, s in enumerate(DEMAND):
            x = 90+i*440; pk = max(DEMAND[s]); now = DEMAND[s][int(t*2.2) % 24]; a = s1*ap(t, .2+i*.12)
            k.box(x, 190, 410, 650, PALE, None, 24, a); k.text(x+205, 250, FULL[s], 32, INK, True, "c", a)
            n = math.ceil(pk*1.2/8); used = now/8
            for j in range(12):
                if j < n: xx, yy = x+45+(j % 3)*112, 690-(j//3)*120; k.box(xx, yy, 96, 100, WHITE, GREY, 12, a, 3); k.box(xx+8, yy+8, 80*max(0, min(1, used-j)), 84, SC[s], None, 8, a)
            k.text(x+205, 822, "mostly idle", 30, SOFT, False, "c", a*ap(t, c[1]+2.5))
    if s2 > 0:
        X0, Y0, w, h = 170, 850, 1480, 620; q = lambda v: Y0-h*v/270; xs = [X0+w*i/23 for i in range(24)]; base = [0]*24; g = ap(t, c[2], 1.6)
        for s, d in DEMAND.items():
            top = [b+v for b, v in zip(base, d)]; k.c.new_path(); [k.c.line_to(x, q(v*g)) for x, v in zip(xs, top)]; [k.c.line_to(x, q(v*g)) for x, v in reversed(list(zip(xs, base)))]
            k.c.close_path(); k.col(SC[s], s2); k.c.fill_preserve(); k.col(WHITE, s2); k.c.set_line_width(3); k.c.stroke(); base = top
        for i in (0, 6, 12, 18, 23): k.text(xs[i], Y0+36, f"{i:02d}:00", 26, SOFT, False, "c", s2)
        for i, s in enumerate(DEMAND): k.box(170+i*395, 172, 30, 30, SC[s], None, 6, s2); k.text(212+i*395, 198, FULL[s], 27, INK, False, "l", s2)
        l = ap(t, c[3]+1.0, 1); k.line([(X0, q(250)), (X0+w*l, q(250))], INK, 4, s2, [16, 12]); k.text(X0+w, q(250)-14, "Separate servers: 250 processors", 32, INK, True, "r", s2*l)
        l = ap(t, c[3]+4.0, 1); k.line([(X0, q(150)), (X0+w*l, q(150))], RED, 6, s2); k.text(X0+w, q(150)-16, "One shared pool: 150 processors", 32, RED, True, "r", s2*l)
    if s3 > 0:
        fair = ap(t, c[5]+.6, 1.2); k.text(90, 190, "A library job goes out of control and asks for 400 processors", 36, SOFT, False, "l", s3)
        k.label(90, 225, 560, 62, "Guaranteed shares" if fair > .5 else "No isolation", None, GREEN if fair > .5 else RED, WHITE, 31, s3)
        for i, s in enumerate(("LMS", "Admission", "SIS", "Library")):
            y = 335+i*140; v = lerp(lerp(100, N["no_isolation_pct"][s], ap(t, c[4]+3, 1)), N["guaranteed_pct"][s], fair); k.text(90, y+62, FULL[s], 36, INK, True, "l", s3)
            k.box(560, y+12, 1100, 80, PALE, None, 12, s3); k.box(560, y+12, 11*v, 80, GREY if s == "Library" else BLUE, None, 12, s3); k.text(1690, y+68, f"{v:.0f}%", 42, INK, True, "l", s3)
        k.text(560, 912, "Share of requested processing power received", 28, SOFT, False, "l", s3)

def axes(k, X0, Y0, w, h, a): k.line([(X0, Y0), (X0+w, Y0)], "#C9CDD3", 3, a)
def p3(k, t, c):
    head(k, 3, "Dynamic scalability"); s1 = 1-ap(t, c[3]-.4, .5); s2 = ap(t, c[3])
    if s1 > 0:
        k.box(90, 180, 840, 700, PALE, None, 24, s1*ap(t, c[1]-.3)); k.box(990, 180, 840, 700, PALE, None, 24, s1*ap(t, c[2]-.3))
        a = s1*ap(t, c[1]); k.text(510, 255, "Scale up", 46, INK, True, "c", a); g = ap(t, c[1]+1.2, 1.2)*.5+ap(t, c[1]+4, 1.2)*.5; w = 170+260*g; h = 120+190*g
        k.server(510-w/2, 740-h, w, h, NAVY, a, .8); k.text(510, 820, "Bigger machine, restart, hard limit", 32, SOFT, False, "c", a)
        m = ap(t, c[1]+6.2); k.line([(200, 405), (820, 405)], RED, 6, a*m, [18, 12]); k.text(820, 388, "largest size", 30, RED, True, "r", a*m)
        a = s1*ap(t, c[2]); k.text(1410, 255, "Scale out", 46, INK, True, "c", a); k.text(1410, 820, "More machines of the same size", 32, SOFT, False, "c", a)
        for i in range(9): k.server(1085+(i % 3)*225, 590-(i//3)*140, 200, 120, NAVY, a*ap(t, c[2]+.4+i*.35, .4), .6)
        if t < c[1]: 
            g = ap(t, .8, 3); pts = [(560+i*8, 780-480*(i/100)**2) for i in range(int(100*g)+1)]; k.line(pts, RED, 10, 1-ap(t, c[1]-.6, .4)); k.text(960, 860, "Requests per second", 34, SOFT, False, "c", (1-ap(t, c[1]-.6, .4))*ap(t, .4))
    if s2 > 0:
        X0, Y0, w, h = 130, 850, 1330, 620; S = R["p34"]["scalability"]; L = R["p34"]["load"]["growth"]; g = ap(t, c[3]+.3, 4.5); n = max(2, int(119*g)+1); q = lambda v: Y0-h*v/1700; xs = [X0+w*i/119 for i in range(120)]
        axes(k, X0, Y0, w, h, s2); k.text(X0+w/2, Y0+48, "Two hours of growing traffic", 30, SOFT, False, "c", s2); e = s2*ap(t, c[3]+4.6)
        for key, col, nm, sub in (("horizontal", BLUE, "Scale out", "0% lost"), ("vertical", AMBER, "Bigger server", f"{S['vertical']['dropped_pct']:.0f}% lost")):
            ys = [q(40*v) for v in S[key]["series"]]; k.line(list(zip(xs, ys))[:n], col, 8, s2); k.text(X0+w+24, ys[-1]+2, nm, 34, INK, True, "l", e); k.text(X0+w+24, ys[-1]+44, sub, 32, SOFT, False, "l", e)
        k.line(list(zip(xs, [q(v) for v in L]))[:n], RED, 6, s2, [16, 12]); k.text(X0+w+24, q(L[-1])+10, "Demand", 34, INK, True, "l", e)

def p4(k, t, c):
    head(k, 4, "Elastic resource capacity"); E = R["p34"]["elasticity"]; L = R["p34"]["load"]["day"]; X0, Y0, w, h = 110, 860, 1240, 560
    q = lambda v: Y0-h*v/54; xs = [X0+w*i/1439 for i in range(0, 1440, 4)]; a = ap(t, c[1]-.6); 
    if t < c[1]:
        b = 1-ap(t, c[1]-.8, .5)
        for i in range(9):
            on = 1 if i < 3 else max(0, ap(t, 1+(i-3)*.35, .3)-ap(t, 5+(8-i)*.35, .3)); k.server(600+(i % 3)*250, 640-(i//3)*170, 220, 140, NAVY, b*on, .7)
        k.text(960, 850, "Grow and shrink, at the right moment", 38, SOFT, False, "c", b); 
        if a <= 0: return
    m1, m2 = ap(t, c[3]-.2, 1), ap(t, c[4]+1.2, 1); f, e, s = E["fixed_peak"]["series"], E["elastic"]["series"], E["elastic_scheduled"]["series"]
    ys = [q(lerp(lerp(f[i], e[i], m1), s[i], m2)) for i in range(0, 1440, 4)]; g = ap(t, c[1]+3.2, 1); k.area(xs, ys, Y0, BLUE, .28*a*g); k.line(list(zip(xs, ys)), BLUE, 6, a*g)
    n = max(2, int(len(xs)*ap(t, c[1]+.6, 2))); k.line([(x, q(L[i*4]/40)) for i, x in enumerate(xs)][:n], RED, 6, a); axes(k, X0, Y0, w, h, a)
    for i, l in ((0, "12:00"), (360, "18:00"), (720, "midnight"), (1080, "06:00")): k.text(X0+w*i/1439+(0 if i else 40), Y0+44, l, 28, SOFT, False, "c", a)
    k.box(120, 158, 34, 34, RED, None, 6, a); k.text(168, 186, "needed", 30, INK, False, "l", a); k.box(330, 158, 34, 34, "#BFD0E6", None, 6, a*g); k.text(378, 186, "paid for", 30, INK, False, "l", a*g)
    cards = [(c[2], "Fixed for the peak", E["fixed_peak"]), (c[3], "Automatic", E["elastic"]), (c[4]+3, "Automatic + schedule", E["elastic_scheduled"])]
    for i, (st, n_, v) in enumerate(cards):
        y = 190+i*230; aa = ap(t, st); last = i == 2; k.box(1420, y, 420, 205, RED if last else PALE, None, 20, aa); fg = WHITE if last else INK
        k.text(1450, y+50, n_, 31, fg, True, "l", aa); k.text(1450, y+126, f"${v['cost_usd']:.2f}", 66, fg, True, "l", aa); k.text(1450, y+176, f"{v['slo_breach_min']} slow minutes", 30, fg if last else SOFT, False, "l", aa)
    z = ap(t, c[3]+6)*(1-m2); xx = X0+w*575/1439; k.line([(xx, 270), (xx, Y0)], RED, 4, z, [8, 10]); k.text(xx-16, 300, "8 slow minutes", 32, RED, True, "r", z)
    z = m2; xx = X0+w*555/1439; k.text(xx-16, 300, "ready at 21:15", 32, NAVY, True, "r", z)

def p5(k, t, c):
    head(k, 5, "Cloud bursting"); B = R["p5"]; on = ap(t, c[2]); rules = ap(t, c[4]); bad = ap(t, c[3]+1.5)*(1-rules)
    k.box(90, 180, 860, 700, PALE, NAVY, 28, ap(t, .2), 4); k.text(130, 245, "University private cluster", 38, NAVY, True, "l", ap(t, .2)); rnd = random.Random(9); kinds = [rnd.random() < .25 for _ in range(60)]
    for i in range(16): 
        busy = ((t*.35+i*.37) % 1); k.box(500+(i % 4)*102, 300+(i//4)*102, 90, 90, WHITE, GREY, 10, ap(t, .3), 3); a = ap(t, c[1]); k.box(508+(i % 4)*102, 308+(i//4)*102, 74, 74*busy, RED if kinds[i] else BLUE, None, 6, a)
    k.text(702, 745, "16 workers", 30, SOFT, False, "c", ap(t, .4)); q = 40*ap(t, c[1]+1, 3)*(1-.75*ap(t, c[2]+2, 5))
    for i in range(int(q)): k.box(130+(i % 5)*66, 660-(i//5)*48, 56, 38, RED if kinds[i+16] else BLUE, None, 6, .95)
    k.text(290, 745, "waiting jobs", 30, SOFT, False, "c", ap(t, c[1]))
    k.box(130, 800, 34, 34, RED, None, 6, ap(t, c[1])); k.text(176, 828, "has personal data", 29, INK, False, "l", ap(t, c[1])); k.box(480, 800, 34, 34, BLUE, None, 6, ap(t, c[1])); k.text(526, 828, "no personal data", 29, INK, False, "l", ap(t, c[1]))
    k.cloud(1230, 160, 590, 370, SKY, BLUE, on); k.text(1530, 400, "Public cloud", 42, NAVY, True, "c", on)
    for i in range(5):
        p = ((t-c[2])*.22+i/5) % 1; red = i % 2 == 0 and bad > .3
        if on: k.box(lerp(960, 1280, p), lerp(500, 390, p)-40*math.sin(p*3.14), 56, 38, RED if red else BLUE, None, 6, on*min(1, p*6, (1-p)*6))
    k.label(1060, 590, 760, 96, f"{B['burst_everything']['sensitive_jobs_sent_out']} student transcripts leave campus", None, ROSE, RED, 34, bad, RED)
    for i, r in enumerate(("Only jobs without personal data", "Only when the queue is over 30 minutes", "Never over the $15 budget")):
        a = ap(t, c[4]+.6+i*1.6)*(1-ap(t, c[5]-.3, .4)); k.box(1060, 570+i*108, 760, 88, PALE, None, 16, a); k.tick(1108, 614+i*108, 19, GREEN, 7, a); k.text(1150, 626+i*108, r, 32, INK, True, "l", a)
    z = ap(t, c[5]); g = B["burst_guarded"]
    for i, (v, l) in enumerate(((f"{g['all_done_after_h']} h", f"instead of {B['private_only']['all_done_after_h']} h"), ("0", "transcripts sent out"), (f"${g['public_cloud_cost_usd']}", "public cloud cost"))):
        k.box(1060+i*258, 590, 244, 250, RED if i == 0 else PALE, None, 20, z); k.text(1182+i*258, 715, v, 58, WHITE if i == 0 else INK, True, "c", z); k.text(1182+i*258, 780, l, 23, WHITE if i == 0 else SOFT, False, "c", z)

def p6(k, t, c):
    head(k, 6, "Redundant storage"); rnd = random.Random(2); badset = set(rnd.sample(range(48), 7)); rans = ap(t, c[4]+2.5, 1.2)*(1-ap(t, c[5]+.8, 1.5)); lost = t > c[2]+.8; back = ap(t, c[2]+5, 2.2); cor = c[3]+1; fix = ap(t, c[3]+4.2, 1.6)
    for z in range(3):
        x = 90+z*410; a = ap(t, .4+z*.3); gone = z == 1 and lost and back <= 0; k.box(x, 180, 380, 600, WHITE if gone else PALE, GREY if gone else None, 24, a, 4, [14, 12] if gone else None); k.text(x+190, 240, f"Zone {'ABC'[z]}", 38, INK, True, "c", a)
        if gone: k.cross(x+190, 500, 70, RED, 18, ap(t, c[2]+.8, .3)); continue
        for i in range(48):
            if z == 1 and lost and i/48 > back: continue
            col = BLUE; aa = a*ap(t, c[1]+i*.03+z*.4, .3)
            if z == 0 and i in badset and t > cor and i/48 >= fix-.02 and fix < 1: col = AMBER
            if i/48 < rans*1.02 and rans > 0: col = RED
            k.box(x+35+(i % 6)*53, 280+(i//6)*58, 42, 47, col, None, 6, aa)
    b = ap(t, c[4]-.2); bb = ap(t, c[5]-.2); k.cyl(1480, 330, 280, 320, NAVY, .35*b+.65*bb if b else 0); k.text(1620, 250, "Separate backup", 38, INK, True, "c", b); k.text(1620, 720, "write once, versioned", 30, SOFT, False, "c", b)
    if bb: k.arrow(1465, 500, 1320, 500, GREEN, 10, bb, ap(t, c[5]+.3, .8))
    msg = [(c[2]+1, c[3]-.3, "Zone B lost: 200 of 200 files readable", GREEN), (c[3]+.8, c[4]-.3, "30 damaged files found and repaired", GREEN), (c[4]+2.5, c[5]-.2, "Three copies, all wrong: 0 of 200 correct", RED), (c[5]+1.5, 1e9, "Restored from backup: 200 of 200 correct", GREEN)]
    for s, e, m, col in msg: k.label(90, 815, 1200, 84, m, None, col, WHITE, 38, ap(t, s)*(1-ap(t, e, .3)))

def arch(k, t, c, still=False):
    if not still: plain(k, "The six patterns together")
    A = [1]*9 if still else [ap(t, x) for x in (c[1], c[1]+2, c[2], c[2]+2.5, c[3], c[4], c[4]+3, c[5], c[5]+2.5)]
    tag = lambda n, x, y, a: (k.dot(x, y, 25, AMBER, a), k.text(x, y+11, str(n), 30, WHITE, True, "c", a))
    k.box(560, 155, 830, 765, PALE, NAVY, 28, A[2], 4); k.text(600, 208, "University private cloud", 32, NAVY, True, "l", A[2])
    for i in range(3): k.person(105+i*48, 330, 18, NAVY, A[0])
    k.text(153, 400, "Users", 32, INK, True, "c", A[0]); k.arrow(215, 335, 262, 335, NAVY, 5, A[0])
    k.label(270, 265, 240, 140, "Secure entry", "HTTPS, WAF, SSO", NAVY, a=A[0], size=31, subsize=24); k.arrow(390, 410, 390, 472, NAVY, 5, A[1]); k.label(270, 480, 240, 140, "Load balancer", "health checks", RED, a=A[1], size=31, subsize=25); tag(1, 270, 480, A[1]); k.arrow(515, 550, 596, 440, NAVY, 5, A[2])
    k.box(605, 235, 740, 330, WHITE, BLUE, 20, A[2], 4); k.text(640, 285, "Shared compute pool", 32, BLUE, True, "l", A[2]); tag(2, 605, 235, A[2])
    for i, (s, sh) in enumerate((("Admission", "45%"), ("LMS", "30%"), ("Library", "15%"), ("SIS", "10%"))): x = 635+i*174; k.box(x, 310, 160, 100, SKY, None, 14, A[3]); k.text(x+80, 356, s, 28, NAVY, True, "c", A[3]); k.text(x+80, 392, f"{sh} minimum", 21, SOFT, False, "c", A[3])
    n = 12 if still else 4+int(5*ap(t, c[3]+.5, 1.5)+3*ap(t, c[3]+3, 1))
    for i in range(12): k.server(637+i*57, 440, 49, 44, NAVY if i < n else "#DDE1E7", A[2], .6 if i < n else 0)
    k.text(975, 535, "Auto scaling + schedule for known deadlines", 28, INK, False, "c", A[4]); tag(3, 1262, 235, A[4]); tag(4, 1322, 235, A[4])
    k.cloud(1450, 170, 420, 300, SKY, BLUE, A[5]); k.text(1665, 362, "Public cloud", 34, NAVY, True, "c", A[5]); k.text(1665, 402, "approved batch jobs", 25, SOFT, False, "c", A[5]); k.arrow(1350, 345, 1465, 345, BLUE, 6, A[5]); tag(5, 1475, 205, A[5])
    k.label(1450, 540, 400, 92, "Student records stay", None, ROSE, RED, 31, A[6], RED); k.line([(1420, 170), (1420, 905)], RED, 5, A[6], [16, 12])
    k.arrow(975, 570, 975, 628, NAVY, 5, A[7])
    for i in range(3): k.cyl(640+i*240, 655, 200, 170, BLUE, A[7]); k.text(740+i*240, 762, f"Zone {'ABC'[i]}", 31, WHITE, True, "c", A[7])
    k.text(975, 878, "Three copies of databases and files, checked on every read", 27, INK, False, "c", A[7]); tag(6, 605, 640, A[7]); k.arrow(1345, 740, 1500, 740, GREEN, 6, A[8]); k.cyl(1515, 665, 180, 160, GREEN, A[8]); k.lines(1712, 730, ["Separate", "backup"], 32, INK, True, "l", A[8])

def tradeoffs(k, t, c):
    plain(k, "Every pattern has a price"); rows = [("Load balancer", "must itself be duplicated", c[1]), ("Shared pool", "needs strict isolation", c[1]+2.6), ("Auto scaling", "does not fix a slow database", c[1]+5), ("Bursting", "transfer cost and privacy", c[2]), ("Three copies", "three times the disk", c[2]+3)]
    f = 1-.0*ap(t, c[3])
    for i, (a_, b, s) in enumerate(rows):
        y = 170+i*118; a = ap(t, s)*f; k.box(90, y, 1000, 100, PALE, None, 18, a); k.text(130, y+63, a_, 37, NAVY, True, "l", a); k.text(1055, y+62, b, 33, INK, False, "r", a)
    a = ap(t, c[3]); k.box(1150, 170, 680, 572, ROSE, None, 24, a); k.text(1190, 240, "What our numbers are", 38, RED, True, "l", a)
    for i, (l, ok) in enumerate((("Real local web servers", 1), ("Real files on disk", 1), ("Models for scaling and cost", 1), ("Measured cloud bills", 0), ("Real student data", 0))):
        y = 320+i*82; aa = ap(t, c[3]+.6+i*.8); (k.tick if ok else k.cross)(1212, y, 18, GREEN if ok else RED, 7, aa); k.text(1256, y+12, l, 35, INK, False, "l", aa)
    k.text(960, 850, "Choose which problem is worth which price", 46, NAVY, True, "c", ap(t, c[4]))

def close(k, t, c):
    e = ap(t, c[2]+2.6, .8); a = 1-e
    if a > 0:
        plain(k, "Deadline night", a); X0, Y0, w = 130, 760, 1660; S = R["p34"]["elasticity"]["elastic_scheduled"]["series"]; L = R["p34"]["load"]["day"]; idx = list(range(510, 840)); g = ease((t-.3)/(c[2]-.2)); n = max(2, int(len(idx)*g)); q = lambda v: Y0-520*v/54
        xs = [X0+w*i/329 for i in range(330)][:n]; k.area(xs, [q(S[i]) for i in idx[:n]], Y0, BLUE, .28*a); k.line(list(zip(xs, [q(S[i]) for i in idx[:n]])), BLUE, 7, a); k.line(list(zip(xs, [q(L[i]/40) for i in idx[:n]])), RED, 6, a); axes(k, X0, Y0, w, 0, a)
        for m, l, y in ((555, "21:15  servers ready", 215), (570, "21:30  message sent", 640), (625, "22:25  one server crashes", 560), (720, "00:00  form closes", 215)):
            z = a*ap(n+510, m, 8); x = X0+w*(m-510)/329; k.line([(x, Y0), (x, Y0+40)], NAVY, 4, z); k.lines(x+(8 if m != 555 else -8), Y0+(50 if m in (570, 720) else 130), l.split("  "), 30, INK, True, "l" if m != 555 else "r", z) if m != 555 else k.lines(x-14, Y0+50, l.split("  "), 30, INK, True, "r", z)
    if e > 0:
        k.box(0, 0, W, H, RED, None, 0, e); k.text(960, 200, "Cloud Architecture in Action", 74, WHITE, True, "c", e); k.text(960, 265, "Boys Group 1  ·  SE-415 Cloud Computing  ·  Instructor: Ms. Maryam Tanveer", 31, WHITE, False, "c", e)
        for i, m in enumerate(("Abdullah Arif  ·  147", "Muhammad Zohaib  ·  148", "Muzammil Shehzad  ·  151", "Hassan Shahbaz  ·  159", "Abdul Rehman  ·  162", "Manan Tanveer  ·  173")): k.text(560 if i % 2 == 0 else 1360, 420+(i//2)*85, m, 40, WHITE, True, "c", e)
        k.lines(960, 760, ["All data is synthetic. Results come from the group's own Python lab (see 4_Source_code).", "Narration: Kokoro, an open-source synthetic voice. Diagrams drawn with Python and Cairo."], 27, WHITE, False, "c", e)

ALL = dict(title=title, problem=problem, p1=p1, p1lab=p1lab, p2=p2, p3=p3, p4=p4, p5=p5, p6=p6, arch=arch, tradeoffs=tradeoffs, close=close)
