"""Pattern 6 - Redundant storage.

A small object store that writes REAL files into three folders. Each folder
stands for one availability zone. Synthetic library files only.
"""
import hashlib
import os
import random
import shutil
import tempfile
import time
from pathlib import Path


def sha(data):
    return hashlib.sha256(data).hexdigest()


class ReplicatedStore:
    """Keeps 3 copies, needs 2 successful writes, checks every read."""

    def __init__(self, root, zones=("zone-a", "zone-b", "zone-c"), write_quorum=2):
        self.zones = [Path(root) / z for z in zones]
        self.quorum, self.index, self.repaired = write_quorum, {}, 0
        for z in self.zones:
            z.mkdir(parents=True)

    def put(self, name, data):
        ok = 0
        for z in self.zones:
            if z.exists():
                (z / name).write_bytes(data)
                ok += 1
        if ok < self.quorum:
            raise IOError(f"only {ok} copies written, {self.quorum} needed")
        self.index[name] = sha(data)

    def get(self, name):
        good, bad = None, []
        for z in self.zones:
            f = z / name
            if not z.exists():
                continue
            data = f.read_bytes() if f.exists() else None
            if data is not None and sha(data) == self.index[name]:
                good = good or data
            else:
                bad.append(f)
        if good is None:
            raise IOError(f"no healthy copy of {name}")
        for f in bad:                     # read repair
            f.write_bytes(good)
            self.repaired += 1
        return good

    def bytes_on_disk(self):
        return sum(f.stat().st_size for z in self.zones if z.exists() for f in z.iterdir())


class VersionedBackup:
    """Separate, write-once copies. Old versions are never overwritten."""

    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True)

    def snapshot(self, store, label):
        folder = self.root / label
        folder.mkdir()                    # fails if the label exists: write once
        for name in store.index:
            (folder / name).write_bytes(store.get(name))

    def restore(self, store, label):
        for f in (self.root / label).iterdir():
            store.put(f.name, f.read_bytes())


def split_with_parity(data):
    """Erasure coding in its simplest form: 2 data parts + 1 XOR parity part."""
    if len(data) % 2:
        data += b"\0"
    h = len(data) // 2
    a, b = data[:h], data[h:]
    return a, b, _xor(a, b)


def rebuild(a, b, p, size):
    """Any ONE of the three parts may be None."""
    a = a if a is not None else _xor(b, p)
    b = b if b is not None else _xor(a, p)
    return (a + b)[:size]


def _xor(x, y):
    return (int.from_bytes(x, "big") ^ int.from_bytes(y, "big")).to_bytes(len(x), "big")


def readable(store, originals):
    n = 0
    for name, data in originals.items():
        try:
            n += store.get(name) == data
        except IOError:
            pass
    return n


def run(files=200, size=64 * 1024, seed=173):
    rnd, out = random.Random(seed), {}
    tmp = tempfile.mkdtemp(prefix="cap_lab_")
    try:
        originals = {f"thesis_{i:03d}.pdf": rnd.randbytes(size) for i in range(files)}
        logical = files * size

        # A. the same disaster with a single copy
        single = ReplicatedStore(f"{tmp}/single", zones=("zone-a",), write_quorum=1)
        for n, d in originals.items():
            single.put(n, d)
        shutil.rmtree(single.zones[0])
        out["single_copy_after_zone_loss"] = readable(single, originals)

        # B. three copies: lose a zone, bring it back empty, let reads repair it
        store = ReplicatedStore(f"{tmp}/live")
        for n, d in originals.items():
            store.put(n, d)
        out["replica_overhead_x"] = round(store.bytes_on_disk() / logical, 2)
        shutil.rmtree(store.zones[1])
        out["three_copies_after_zone_loss"] = readable(store, originals)
        store.zones[1].mkdir()
        out["after_zone_returns"] = readable(store, originals)
        out["copies_rebuilt"] = store.repaired

        # C. silent corruption of 30 files in one zone
        store.repaired = 0
        for n in rnd.sample(sorted(originals), 30):
            f = store.zones[0] / n
            raw = bytearray(f.read_bytes())
            raw[rnd.randrange(size)] ^= 0xFF
            f.write_bytes(raw)
        out["corrupted_files"] = 30
        out["readable_after_corruption"] = readable(store, originals)
        out["corruptions_repaired"] = store.repaired

        # D. ransomware writes through the normal API, so all copies are "valid" and wrong
        backup = VersionedBackup(f"{tmp}/backup")
        backup.snapshot(store, "monday")
        for n in originals:
            store.put(n, b"ENCRYPTED" + os.urandom(64))
        out["replicas_after_ransomware"] = readable(store, originals)
        t = time.perf_counter()
        backup.restore(store, "monday")
        out["restore_seconds"] = round(time.perf_counter() - t, 3)
        out["after_backup_restore"] = readable(store, originals)

        # E. erasure coding: lose any one part of every file
        ok = stored = 0
        for i, d in enumerate(originals.values()):
            parts = list(split_with_parity(d))
            stored += sum(map(len, parts))
            parts[i % 3] = None
            ok += rebuild(*parts, len(d)) == d
        out["erasure_overhead_x"] = round(stored / logical, 2)
        out["erasure_rebuilt"] = ok
        out["files"] = files
        return out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
