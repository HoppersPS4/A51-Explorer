"""One-to-one comparison of two build indexes."""
import json
from . import assets

ONLY_A, ONLY_B, CHANGED, SAME = "a", "b", "c", "s"


class Row:
    __slots__ = ("name", "a", "b", "status", "twin")

    def __init__(self, name, a, b):
        self.name, self.a, self.b, self.twin = name, a, b, None
        self.status = ONLY_A if b is None else ONLY_B if a is None else SAME if a["h2"] == b["h2"] else CHANGED


def load(v):
    with open(assets.index_path(v), encoding="utf-8") as f:
        return json.load(f)


def rows(A, B):
    a, b = {i["n"]: i for i in A}, {i["n"]: i for i in B}
    out = [Row(n, a.get(n), b.get(n)) for n in sorted(a.keys() | b.keys())]
    ha = {h: i["n"] for i in reversed(A) for h in i["h"]}
    hb = {h: i["n"] for i in reversed(B) for h in i["h"]}
    for r in out:  # identical content under another name was renamed, not cut
        if r.status == ONLY_A:
            r.twin = next((hb[h] for h in r.a["h"] if h in hb), None)
        elif r.status == ONLY_B:
            r.twin = next((ha[h] for h in r.b["h"] if h in ha), None)
    return out


def closest_map(item, maps):
    """the map in the other build sharing the largest part of its model set"""
    g = set(item["g"])
    best = max(maps, key=lambda m: len(g & set(m["g"])) / len(g | set(m["g"])), default=None)
    if best is None:
        return None, 0
    return best, len(g & set(best["g"])) / len(g | set(best["g"]))
