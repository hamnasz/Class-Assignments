"""Narration of 'Cloud Architecture in Action'. Voice: Kokoro (open source, synthetic)."""
import json, os, re, sys
SCENES = [
("title", [
 "It is half past nine at night. Admissions close at midnight.",
 "A reminder message has just gone out to every applicant, and thousands of them are opening the same website.",
 "This is Cloud Architecture in Action: six patterns that decide whether that website survives the night."]),
("problem", [
 "Our example university runs four online services.",
 "The admission portal is quiet for weeks, then explodes on deadline day.",
 "The learning management system is busy in class hours.",
 "The student information system holds grades and personal records, so it must always be correct and private.",
 "And the digital library keeps growing, and does its heavy work at night.",
 "Four services, four different rhythms. One fixed set of servers cannot suit them all."]),
("p1", [
 "Pattern one: workload distribution.",
 "Instead of one server, a load balancer stands in front of several, and shares the requests between them.",
 "It also asks every server, again and again: are you healthy?",
 "When a server crashes, the balancer stops sending it work, and retries the failed request somewhere else."]),
("p1lab", [
 "We tested this with real web servers on our own computer, and crashed one of the four in the middle of the test.",
 "Without health checks, one hundred and ninety six of twelve hundred requests failed.",
 "With health checks, thirty nine failed, in the short moment before the crash was noticed.",
 "With health checks and one retry, not a single request was lost."]),
("p2", [
 "Pattern two: resource pooling.",
 "If every service buys servers for its own worst hour, most of them sit idle.",
 "But the peaks come at different times. The library is busy at night, classes in the morning, admissions in the evening.",
 "So the services share one pool. In our model, two hundred and fifty processors became one hundred and fifty: forty percent less.",
 "Sharing has a danger, the noisy neighbour. One runaway job can starve everyone else.",
 "The answer is a guaranteed share for each service. Then only the runaway job slows down."]),
("p3", [
 "Pattern three: dynamic scalability. What happens when the load keeps growing?",
 "One way is to scale up: move to a bigger machine. It is simple, but it needs a restart, and one day there is no bigger machine.",
 "The other way is to scale out: add more machines of the same size.",
 "In our two hour growth test, the bigger server lost fourteen percent of requests. Scaling out lost none."]),
("p4", [
 "Pattern four: elastic capacity. Scalability is about growing. Elasticity is about growing and shrinking, at the right moment.",
 "Here is our deadline day. The red line is what the portal needs. The blue area is what we pay for.",
 "Enough servers for the peak, running all day, cost fifty four dollars. Almost ninety percent of that capacity is never used.",
 "Automatic scaling costs under twelve dollars. But new servers need three minutes to start, so for eight minutes the portal is slow, and some requests are lost.",
 "The deadline is no surprise, though. If we add servers at a quarter past nine, before the rush, nothing is lost, and the day costs less than thirteen dollars."]),
("p5", [
 "Pattern five: cloud bursting.",
 "In result week, the university's private cluster gets three hundred and sixty jobs, and the queue would take over nine hours.",
 "Bursting sends the overflow to a public cloud, only while it is needed.",
 "But not everything may leave the campus. If we burst everything, forty six student transcripts go out with the rest.",
 "So we add rules: only jobs without personal data, only when the queue is long, and never over the budget.",
 "Every job still finishes in under five hours, and every transcript stays home."]),
("p6", [
 "Pattern six: redundant storage.",
 "Every library file is kept as three copies, in three separate zones.",
 "We deleted a whole zone. All two hundred files could still be read, and the missing copies were rebuilt.",
 "Then we damaged thirty files in secret. Checksums found every one, and repaired it from a good copy.",
 "But then we imitated ransomware. It overwrote the files through the normal route, so all three copies were wrong together.",
 "Only the separate backup brought them back. Copies keep you online. Backups let you go back in time. You need both."]),
("arch", [
 "Now put the six together.",
 "Students arrive through a secure entry point, and a load balancer spreads them out.",
 "The services run in one shared pool, with a guaranteed share for each.",
 "The pool grows and shrinks with demand, and gets ready early for known deadlines.",
 "Approved batch jobs may burst to a public cloud, while student records stay on the private side.",
 "And under everything, three copies of the data, and a backup that nobody can overwrite."]),
("tradeoffs", [
 "None of this is free.",
 "A load balancer must itself be duplicated. A pool needs strict isolation. Scaling servers does not help if the database is the bottleneck.",
 "Bursting brings transfer costs and privacy questions. And three copies need three times the disk.",
 "Our numbers come from a small lab and simple models, not from a real cloud bill. They show how the patterns behave, not exactly what a university would pay.",
 "Good architecture is choosing which problem is worth which price."]),
("close", [
 "Back to our deadline night. The message goes out. The servers are already waiting. One of them crashes, and nobody notices.",
 "At midnight the form closes, and the extra servers switch themselves off.",
 "That is cloud architecture in action."]),
]
if __name__ == "__main__":
    import numpy as np, soundfile as sf
    from kokoro_onnx import Kokoro
    os.makedirs("audio", exist_ok=True)
    k = Kokoro("kokoro-v1.0.onnx", "voices-v1.0.bin")

    SR = 24000; GAP = 0.32; only = sys.argv[1:]; times = json.load(open("times.json")) if only else {}
    for name, lines in SCENES:
        if only and name not in only: continue
        parts, t, cues = [np.zeros(int(.7*SR), np.float32)], 0.7, []
        for ln in lines:
            a, sr = k.create(ln, voice="bm_george", speed=0.98, lang="en-gb")
            a = np.asarray(a, np.float32); nz = np.flatnonzero(np.abs(a) > .004); a = a[max(0,nz[0]-600):nz[-1]+1800]
            cues.append([round(t,3), round(t+len(a)/SR,3), ln]); parts += [a, np.zeros(int(GAP*SR), np.float32)]; t += len(a)/SR+GAP
        parts.append(np.zeros(int(.7*SR), np.float32)); w = np.concatenate(parts)
        n = int(np.ceil(len(w)/SR*30)); w = np.pad(w, (0, n*SR//30-len(w)))
        sf.write(f"audio/{name}.wav", w, SR); times[name] = {"frames": n, "cues": cues}; print(name, round(n/30,1), flush=True)
        json.dump(times, open("times.json","w"), indent=1)
    print("TOTAL", sum(v["frames"] for v in times.values())/30)
