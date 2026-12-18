"""Per-version asset index (cached as JSON) and payload builders used by the viewer."""
import json
import os
import re
import struct
import time
import numpy as np
from . import dfs, formats as F, versions

CACHE = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "cache"))
INDEX_VERSION = 8
TEX, GEO, MAP, AUD = (".XBMP", ".ENVMAP"), (".RIGIDGEOM", ".SKINGEOM"), (".PLAYSURFACE",), (".AUDIOPKG",)


class Version:
    def __init__(self, v):
        self.v = v
        self.root = versions.root(v)
        self.paths = dfs.find_archives(self.root)
        self.arch = [dfs.Dfs(p) for p in self.paths]
        self.labels = [os.path.relpath(p, self.root).replace("\\", "/")[:-4] for p in self.paths]
        self.by = {}
        for ai, a in enumerate(self.arch):
            for ei, e in enumerate(a.entries):
                self.by.setdefault(e.name, []).append((ai, ei))

    def entry(self, ai, ei):
        return self.arch[ai].entries[ei]

    def read(self, ai, ei, limit=None):
        a = self.arch[ai]
        return a.read(a.entries[ei], limit)

    def resolve(self, name, near):
        """same-named assets can differ per level: prefer the same archive, then the same folder, then anything"""
        hits = self.by.get(name)
        if not hits:
            return None
        folder = os.path.dirname(self.labels[near])
        return min(hits, key=lambda h: (h[0] != near, os.path.dirname(self.labels[h[0]]) != folder, h))

    def map_name(self, ai, ei):
        lab = self.labels[ai].split("/")
        n = os.path.splitext(self.entry(ai, ei).name)[0]
        return "/".join(lab[-3:-1]) if n == "LEVEL_DATA" else n


_open = {}


def get(v):
    if v not in versions.VERSIONS:
        raise KeyError(v)
    if v not in _open or _open[v].root != versions.root(v):
        _open[v] = Version(v)
    return _open[v]


# ---------------------------------------------------------------- index
def _add(table, name, h, ref, where, info, size, full=None):
    it = table.setdefault(name, dict(n=name, h=[], r=[], i=info, s=size, w=[], f=[]))
    if h not in it["h"]:
        it["h"].append(h)
        it["r"].append(list(ref))
        if full:
            it["f"].append(full)
    if where not in it["w"]:
        it["w"].append(where)


def _sample_hash(data, q):
    parts = [q["rate"], q["ch"], q["n"]]
    for o in q["offs"]:
        parts.append(data[o:o + q["size"]])
    return F.digest(*parts)


def build(v, log=print):
    t0 = time.time()
    fp = versions.fingerprint(v)
    V = get(v)
    tex, mod, aud, maps, files = {}, {}, {}, {}, {}
    memo, errors = {}, []
    old = set()  # textures named by the materials of early builds use the older naming scheme
    if any(a.version == 1 for a in V.arch):
        for n, refs in V.by.items():
            if n.endswith(GEO):
                old |= {m["tex"] for m in F.geom(V.read(*refs[0]), n.endswith(".SKINGEOM")).mats}
    for ai, a in enumerate(V.arch):
        lab = V.labels[ai]
        for ei, e in enumerate(a.entries):
            x = os.path.splitext(e.name)[1]
            ref = (ai, ei)
            try:
                if x == ".PSS":  # movies are hundreds of MB: compare size plus the first megabyte
                    _add(files, e.name, F.digest(e.size, a.read(e, 1 << 20)), ref, lab, "movie (size + first MB compared)", e.size)
                    continue
                d = a.read(e)
                raw = F.digest(d)
                if x in TEX:
                    if raw not in memo:
                        b = F.bitmap_info(d)
                        # hash the decoded picture: mip tables contain uninitialised bytes
                        memo[raw] = (F.digest(b["w"], b["h"], F.bitmap(d).tobytes()), "%d×%d %s%s" % (b["w"], b["h"], b["fmt"], " +mips" if b["mips"] else ""))
                    _add(tex, F.tex_key(e.name, e.name in old), memo[raw][0], ref, lab, memo[raw][1], e.size, e.name)
                elif x in GEO:
                    if raw not in memo:
                        g = F.geom(d, x == ".SKINGEOM")
                        memo[raw] = (F.geom_digest(g), "%s, %d tris, %d bones" % ("skinned" if x == ".SKINGEOM" else "rigid", g.faces, g.bones))
                    h, info = memo[raw]
                    _add(mod, e.name, h, ref, lab, info, e.size)
                elif x in MAP:
                    ver, names, recs = F.playsurface(d)
                    n = sum(len(s) for _, s, _ in recs)
                    h = F.digest(*[p for _, s, c in recs for k in s for p in (names[k[0]], k[2].tobytes())], *[c.tobytes() for _, _, c in recs])
                    name = V.map_name(ai, ei)
                    _add(maps, name, h, ref, lab, "%d pieces, %d models" % (n, len(names)), e.size)
                    maps[name]["g"] = sorted(set(names))
                elif x in AUD:
                    pkg = e.name[:-9]
                    used = {}
                    for k, q in enumerate(F.audiopkg(d)):
                        label = q["names"][0] if q["names"] else "sample"
                        c = used[label] = used.get(label, 0) + 1
                        nm = pkg + " / " + label + ("" if c == 1 else " #%d" % c)
                        sec = q["n"] / max(q["rate"], 1)
                        _add(aud, nm, _sample_hash(d, q), (ai, ei, k), lab, "%.2f s, %d Hz %s%s" % (
                            sec, q["rate"], "stereo" if q["ch"] == 2 else "mono", ", streamed" if q["cold"] else ""), q["size"])
                else:
                    raise ValueError("other")
            except Exception as ex:
                if str(ex) != "other":
                    errors.append("%s (%s): %s" % (e.name, lab, ex))
                nm = e.name
                if nm.startswith("LEVEL_DATA."):
                    nm = V.map_name(ai, ei).replace("/LEVEL_DATA", "") + "/" + nm if "/" in lab else nm
                    nm = "/".join(lab.split("/")[-3:-1]) + "/" + e.name
                _add(files, nm, F.digest(a.read(e)), ref, lab, "", e.size)
    for dp, dn, fn in os.walk(V.root):
        for f in fn:
            if re.search(r"\.(dfs|00\d)$", f, re.I):
                continue
            p = os.path.join(dp, f)
            rel = os.path.relpath(p, V.root).replace("\\", "/")
            _add(files, "DISC/" + rel.upper(), F.digest(open(p, "rb").read()), (-1, rel), "disc", "loose file on disc", os.path.getsize(p))
    out = dict(v=v, iv=INDEX_VERSION, fp=fp, errors=errors,
               textures=list(tex.values()), audio=list(aud.values()), models=list(mod.values()), maps=list(maps.values()), files=list(files.values()))
    for k in ("textures", "audio", "models", "maps", "files"):
        for it in out[k]:
            it["h2"] = sorted(it["h"])
        out[k].sort(key=lambda i: i["n"])
    os.makedirs(CACHE, exist_ok=True)
    tmp = os.path.join(CACHE, v + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, separators=(",", ":"), ensure_ascii=False)
    os.replace(tmp, os.path.join(CACHE, v + ".json"))
    log("%s indexed in %.0f s: %s, %d not decoded" % (v, time.time() - t0, {k: len(out[k]) for k in ("textures", "audio", "models", "maps", "files")}, len(errors)))


def index_path(v):
    p = os.path.join(CACHE, v + ".json")
    try:
        with open(p, encoding="utf-8") as f:
            head = f.read(200)
        if '"iv":%d,"fp":"%s"' % (INDEX_VERSION, versions.fingerprint(v)) in head:
            return p
    except OSError:
        pass
    return None


def forget(v):
    """drop everything kept about a build that left the list; the game folder is not touched"""
    _open.pop(v, None)
    try:
        os.remove(os.path.join(CACHE, v + ".json"))
    except OSError:
        pass


# ---------------------------------------------------------------- payloads
VERT = np.dtype([("p", "<3f4"), ("uv", "<2f4"), ("c", "u1", 4), ("n", "i1", 4)])


def _pack(meta, groups, chunks):
    """groups keyed by draw state; chunks = list of vertex arrays per group"""
    out, start = [], 0
    for key, arrs in chunks.items():
        n = sum(len(a) for a in arrs)
        g = dict(groups[key], start=start, count=n)
        start += n
        out.append(g)
    meta["groups"] = out
    body = b"".join(a.tobytes() for arrs in chunks.values() for a in arrs)
    j = json.dumps(meta).encode()
    j += b" " * (-len(j) % 4)
    return struct.pack("<I", len(j)) + j + body


def _verts(dl, M=None, color=None):
    t = dl["tris"].ravel()
    v = np.zeros(len(t), VERT)
    p, n = dl["pos"], dl["nrm"]
    if M is not None:
        p = p @ M[:3, :3] + M[3, :3]
        n = n @ M[:3, :3]
    v["p"] = p[t]
    v["uv"] = dl["uv"][t]
    v["n"][:, :3] = np.clip(n[t] * 127, -127, 127)
    v["c"] = 128 if color is None else color[t]
    v["c"][:, 3] = 255 if color is None else v["c"][:, 3]
    return v


def model(v, ai, ei):
    V = get(v)
    name = V.entry(ai, ei).name
    g = F.geom(V.read(ai, ei), name.endswith(".SKINGEOM"))
    groups, chunks = {}, {}
    for i, (mesh, lod0, mat, dl) in enumerate(F.geom_parts(g, False)):
        if not len(dl["tris"]):
            continue
        r = V.resolve(mat["tex"], ai) if mat["tex"] else None
        groups[i] = dict(mesh=mesh, lod0=lod0, tex=r, texname=mat["tex"], type=mat["type"], flags=mat["flags"])
        chunks[i] = [_verts(dl)]
    return _pack(dict(name=name, faces=g.faces, verts=g.verts, bones=g.bones, gv=g.version), groups, chunks)


def _color16(c):
    out = np.empty((len(c), 4), np.uint8)
    out[:, 0] = (c & 31) << 3
    out[:, 1] = (c >> 5 & 31) << 3
    out[:, 2] = (c >> 10 & 31) << 3
    out[:, 3] = 255
    return out


def _pieces(v, ai, ei):
    """placed model names with rounded placement, used to spot pieces the other version lacks"""
    _ver, names, recs = F.playsurface(get(v).read(ai, ei))
    out = {}
    for _ri, surf, _c in recs:
        for gi, _z, M, _o, _b in surf:
            k = (names[gi], tuple(np.round(M[:3, :3].ravel(), 1) + 0.0), tuple(np.round(M[3, :3] / 4).astype(int)))
            out[k] = out.get(k, 0) + 1
    return out


def world(v, ai, ei, other=None):
    V = get(v)
    ver, names, recs = F.playsurface(V.read(ai, ei))
    theirs = _pieces(*other) if other else None
    extra, marks = {}, []
    cache, groups, chunks = {}, {}, {}
    pieces = missing = 0
    for _ri, surf, col in recs:
        rgba = _color16(col)
        for gi, _zone, M, cofs, bb in surf:
            if gi not in cache:
                r = V.resolve(names[gi], ai)
                cache[gi] = None
                if r:
                    g = F.geom(V.read(*r), False)
                    cache[gi] = [(m, dl, V.resolve(m["tex"], r[0]) if m["tex"] else None) for _, _, m, dl in F.geom_parts(g, True)]
            if cache[gi] is None:
                missing += 1
                continue
            pieces += 1
            uniq = False
            if theirs is not None:
                pk = (names[gi], tuple(np.round(M[:3, :3].ravel(), 1) + 0.0), tuple(np.round(M[3, :3] / 4).astype(int)))
                if theirs.get(pk, 0) > 0:
                    theirs[pk] -= 1
                else:
                    uniq = True
                    extra[names[gi]] = extra.get(names[gi], 0) + 1
                    marks.append(((bb[0] + bb[4]) / 2, max(bb[1], bb[5]), (bb[2] + bb[6]) / 2, names[gi][:-10]))
            for m, dl, r in cache[gi]:
                n = len(dl["pos"])
                if not len(dl["tris"]):
                    continue
                o = cofs + dl["color"]
                c = rgba[o:o + n] if o >= 0 and o + n <= len(rgba) else None
                k = (r, m["type"], m["flags"], uniq)
                if k not in groups:
                    groups[k] = dict(tex=r, texname=m["tex"], type=m["type"], flags=m["flags"], lod0=True, mesh="", uniq=uniq)
                    chunks[k] = []
                chunks[k].append(_verts(dl, M, c))
    return _pack(dict(name=V.map_name(ai, ei), pieces=pieces, missing=missing, marks=marks,
                      extra=sorted(([n[:-10], c] for n, c in extra.items()), key=lambda x: (-x[1], x[0])) if other else None), groups, chunks)


def file_preview(v, ai, ei):
    V = get(v)
    if ai == -1:
        p = os.path.normpath(os.path.join(V.root, ei))
        if not p.startswith(os.path.normpath(V.root) + os.sep):
            raise KeyError(ei)
        with open(p, "rb") as f:
            d = f.read(400000)
        name = os.path.basename(p)
    else:
        name = V.entry(ai, ei).name
        d = V.read(ai, ei, 400000)
    up = name.upper()
    if up.endswith(".STRINGBIN"):
        t = re.findall(rb"(?:[\x20-\x7e\xa0-\xff\n\r]\x00){2,}", d)
        return "text", "\n".join(s.decode("utf-16le") for s in t)
    head = d[:4000]
    if head and sum(c in b"\r\n\t" or 32 <= c < 127 for c in head) / len(head) > 0.95:
        return "text", d.decode("latin1")
    if up.endswith((".LEV_DICT", ".TMPL_DCT")):
        return "text", d.replace(b"\0", b"\n").decode("latin1")
    lines = []
    for o in range(0, min(len(d), 8192), 16):
        b = d[o:o + 16]
        lines.append("%06x  %-47s  %s" % (o, b.hex(" "), "".join(chr(c) if 32 <= c < 127 else "." for c in b)))
    return "hex", "\n".join(lines)
