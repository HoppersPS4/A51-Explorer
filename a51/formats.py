"""Decoders for Area 51 (PS2) assets. Layouts follow the engine's published structs (geom v30),
plus the older v17 layout used by early builds, which was worked out from the files."""
import hashlib
import re
import struct
import numpy as np


def u(fmt, d, o=0):
    return struct.unpack_from("<" + fmt, d, o)


def cstr(d, o=0, n=None):
    end = d.find(b"\0", o, None if n is None else o + n)
    if end < 0:
        end = len(d) if n is None else o + n
    return d[o:end].decode("latin1")


def digest(*parts):
    h = hashlib.blake2b(digest_size=10)
    for p in parts:
        h.update(p if isinstance(p, (bytes, bytearray, memoryview)) else str(p).encode())
        h.update(b"|")
    return h.hexdigest()


def basename(p):
    return p.replace("/", "\\").split("\\")[-1].upper()


# ---------------------------------------------------------------- textures
_ORD = ["RGBA_8888", "RGBU_8888", "ARGB_8888", "URGB_8888", "RGB_888", "RGBA_4444", "ARGB_4444", "RGBA_5551",
        "RGBU_5551", "ARGB_1555", "URGB_1555", "RGB_565"]


def _fmt(f):
    """format id -> (bpp, colour layout name written high bits first)"""
    if 1 <= f <= 24:
        return None, _swap(f - 1)
    if 25 <= f <= 48:
        return 8, _swap(f - 25)
    if 49 <= f <= 72:
        return 4, _swap(f - 49)
    raise ValueError("unsupported bitmap format %d" % f)


def _swap(i):
    n = _ORD[i % 12]
    if i >= 12:
        n = n.translate(str.maketrans("RB", "BR"))
    return n


def fmt_name(f):
    try:
        b, n = _fmt(f)
        return ("P%d " % b if b else "") + n
    except ValueError:
        return {73: "DXT1", 75: "DXT3", 77: "DXT5", 78: "A8"}.get(f, "format %d" % f)


def _colors(raw, layout):
    chan, bits = layout.split("_")
    bits = [int(c) for c in bits]
    total = sum(bits)
    if total == 24:
        a = np.frombuffer(raw, np.uint8).reshape(-1, 3).astype(np.uint32)
        v = a[:, 0] | a[:, 1] << 8 | a[:, 2] << 16
    else:
        v = np.frombuffer(raw, np.uint32 if total == 32 else np.uint16).astype(np.uint32)
    out = np.full((len(v), 4), 255, np.uint8)
    sh = total
    for c, b in zip(chan, bits):
        sh -= b
        if c != "U":
            x = (v >> sh) & ((1 << b) - 1)
            out[:, "RGBA".index(c)] = x * 255 // ((1 << b) - 1)
    return out


def bitmap_info(d):
    ds, cs, w, h, pw, fl, nm, f = u("8i", d)
    return dict(w=w, h=h, mips=nm, fmt=fmt_name(f))


def bitmap(d):
    """-> (H,W,4) uint8 RGBA"""
    ds, cs, w, h, pw, fl, nm, f = u("8i", d)
    px = d[32:32 + ds]
    clut = d[32 + ds:32 + ds + cs]
    if nm:
        off, mw, mh = u("ihh", px, 0)
        px = px[off:]
    if f == 78:
        a = np.frombuffer(px, np.uint8, pw * h).reshape(h, pw)[:, :w]
        return np.dstack([np.full_like(a, 255)] * 3 + [a])
    bpp, layout = _fmt(f)
    if bpp is None:
        n = sum(int(c) for c in layout.split("_")[1]) // 8
        img = _colors(px[:pw * h * n], layout).reshape(h, pw, 4)
    else:
        pal = _colors(clut, layout)
        if bpp == 8:
            if fl & 0x100:  # PS2 CSM1 ordering
                i = np.arange(256)
                pal = pal[(i & 0xE7) | ((i & 8) << 1) | ((i & 16) >> 1)]
            idx = np.frombuffer(px, np.uint8, pw * h)
        else:
            b = np.frombuffer(px, np.uint8, pw * h // 2)
            lo, hi = b & 15, b >> 4
            idx = np.stack([lo, hi] if fl & 0x200 else [hi, lo], 1).ravel()
        img = pal[idx].reshape(h, pw, 4)
    img = img[:, :w].copy()
    return img


# ---------------------------------------------------------------- geometry
class Geom:
    """meshes: [{name, lod0, parts:[dlist index]}]; dlists: [{pos,uv,nrm,tris,color}]; submesh -> material -> texture"""


def geom(d, skin):
    sig, _ver, ns, nt, nd = u("5I", d)
    if sig != 0x56656E49:
        raise ValueError("bad geometry signature")
    s = d[20:20 + ns]
    table = len(s) - nt * 16
    ref = {}
    for i in range(nt):
        off, cnt, at, fl = u("4i", s, table + i * 16)
        ref[off] = (cnt, at)
    g = Geom()
    new = u("h", s, 36)[0] == 30 and u("h", s, 32)[0] == 4
    g.version = 30 if new else u("i", s, 40)[0]
    if not new and g.version != 17:
        raise ValueError("unknown geometry version %s" % g.version)
    g.bbox = u("8f", s, 0)
    meshes, subs, mats = [], [], []
    if new:
        nm, nsub, nmat, ntex = u("4h", s, 52)
        nvm = u("h", s, 64)[0]
        g.faces, g.verts, g.bones = u("3h", s, 38)
        so = ref[132][1] if 132 in ref else 0
        tex = [basename(cstr(s, so + u("2h", s, ref[104][1] + i * 4)[1])) for i in range(ntex)] if ntex else []
        for i in range(nmat):
            o = ref[100][1] + i * 24
            fl, ty, n, it, nv, iv = u("H5b", s, o + 16)
            mats.append(dict(type=ty, flags=fl, tex=tex[it] if n and 0 <= it < len(tex) else None))
        for i in range(nsub):
            subs.append(u("2h", s, ref[96][1] + i * 12))
        mask = None
        if nvm and 120 in ref and 116 in ref:
            mask = 0
            for i in range(nvm):
                _n, nl, il = u("3h", s, ref[120][1] + i * 6)
                if nl:
                    mask |= u("Q", s, ref[116][1] + il * 8)[0]
        for i in range(nm):
            o = ref[92][1] + i * 48
            no, n, first = u("3h", s, o + 32)
            meshes.append(dict(name=cstr(s, so + no), subs=list(range(first, first + n)), lod0=mask is None or bool(mask >> i & 1)))
        dl = 144 if skin else 224
    else:
        g.faces, g.verts, g.bones = u("3i", s, 44)
        nm, nsub, nmat, ntex = (u("i", s, o)[0] for o in (60, 68, 76, 84))
        tex = [basename(cstr(s, ref[88][1] + i * 256, 256)) for i in range(ntex)] if ntex else []
        for i in range(nmat):
            ty, n, it = u("3i", s, ref[80][1] + i * 100)
            mats.append(dict(type=ty, flags=0, tex=tex[it] if n and 0 <= it < len(tex) else None))
        for i in range(nsub):
            subs.append(u("2i", s, ref[72][1] + i * 16))
        best = {}
        for i in range(nm):
            o = ref[64][1] + i * 80
            n, first = u("2i", s, o + 64)
            name = cstr(s, o, 32)
            m = re.search(r"_L(\d)_", name)
            base, lv = (re.sub(r"_L\d_", "_", name), int(m.group(1))) if m else (name + str(i), 0)
            best[base] = min(best.get(base, 99), lv)
            meshes.append(dict(name=name, subs=list(range(first, first + n)), _k=(base, lv)))
        for m in meshes:
            b, lv = m.pop("_k")
            m["lod0"] = best[b] == lv
        dl = 112 if skin else 192
    g.meshes, g.subs, g.mats = meshes, subs, mats
    n = u("i", s, dl)[0]
    at = ref[dl + 4][1] if dl + 4 in ref else 0
    g.dlists = [(_skin_dl(s, at + i * 40, ref, new) if skin else _rigid_dl(s, at + i * 24, ref)) for i in range(n)]
    return g


def _tris(adc):
    k = np.nonzero((adc & 0x8000) == 0)[0]
    k = k[k >= 2]
    flip = (adc[k] & 0x20) != 0
    t = np.stack([k - 2, k - 1, k], 1)
    t[flip] = t[flip][:, [0, 2, 1]]
    return t


def _rigid_dl(s, o, ref):
    n, _a, _b, _c, bone, col = u("6i", s, o)
    if not n:
        z = np.zeros((0, 3), np.float32)
        return dict(pos=z, uv=z[:, :2], nrm=z, tris=np.zeros((0, 3), int), color=0)
    raw = np.frombuffer(s, np.float32, n * 4, ref[o + 12][1]).reshape(-1, 4)
    adc = np.frombuffer(s, np.uint32, n * 4, ref[o + 12][1]).reshape(-1, 4)[:, 3]
    uv = np.frombuffer(s, np.int16, n * 2, ref[o + 4][1]).reshape(-1, 2) / 4096.0
    nr = np.frombuffer(s, np.int8, n * 3, ref[o + 8][1]).reshape(-1, 3) / 127.0
    return dict(pos=raw[:, :3].copy(), uv=uv.astype(np.float32), nrm=nr.astype(np.float32), tris=_tris(adc), color=col)


def _skin_dl(s, o, ref, fixed=True):
    nc, _, nuv, _, npos, _, nbi, _, nn, _ = u("10i", s, o)
    if not npos:
        return _rigid_dl(b"\0" * 24, 0, {})
    if fixed:
        p = np.frombuffer(s, np.int16, npos * 4, ref[o + 20][1]).reshape(-1, 4)
        pos, adc = p[:, :3] / 16.0, p[:, 3].astype(np.uint16)
    else:  # v17 keeps full float positions
        pos = np.frombuffer(s, np.float32, npos * 4, ref[o + 20][1]).reshape(-1, 4)[:, :3]
        adc = np.frombuffer(s, np.uint32, npos * 4, ref[o + 20][1]).reshape(-1, 4)[:, 3]
    uv = np.frombuffer(s, np.int16, nuv * 2, ref[o + 12][1]).reshape(-1, 2) / 4096.0
    nr = np.frombuffer(s, np.int8, nn * 4, ref[o + 36][1]).reshape(-1, 4)[:, :3] / 127.0
    # batches of vertices are separate strips; the first two verts of each carry the restart bit
    return dict(pos=pos.astype(np.float32), uv=uv.astype(np.float32), nrm=nr.astype(np.float32),
                tris=_tris(adc), color=0)


def tex_key(name, old=False):
    """later builds append a compression tag such as [8_0000] to texture names, the early exporter (old=True)
    appended a plain 0 or a long number; drop either so versions line up"""
    return re.sub(r"(-?\d{8,}|0)(?=\.)" if old else r"\[[^\]]*\](?=\.)", "", name)


_MIX = np.array([0x9E3779B97F4A7C15, 0xC2B2AE3D27D4EB4F, 0x165667B19E3779F9, 0x27D4EB2F165667C5, 0x85EBCA77C2B2AE63], np.uint64)


def geom_digest(g):
    """fingerprint of the triangles and textures only: ignores strip order, whole-number UV shifts,
    sub-1/16-unit rounding and the uninitialised bytes the engine left in these files"""
    parts = []
    for dl, mt in g.subs:
        x = g.dlists[dl]
        if not len(x["tris"]):
            continue
        q = np.concatenate([np.trunc(x["pos"] * 16).astype(np.int64), np.round(x["uv"] * 4096).astype(np.int64) & 4095], 1).astype(np.uint64)
        h = (q * _MIX).sum(1, dtype=np.uint64)
        h = (h ^ (h >> np.uint64(29))) * _MIX[1]
        h ^= h >> np.uint64(32)
        parts.append(digest(tex_key(g.mats[mt]["tex"] or "", g.version == 17), np.sort(h[x["tris"]].sum(1, dtype=np.uint64)).tobytes()))
    return digest(*sorted(parts))

def geom_parts(g, lod0=True):
    """-> [(mesh name, lod0, material, dlist)]"""
    out = []
    for m in g.meshes:
        if lod0 and not m["lod0"]:
            continue
        for si in m["subs"]:
            dl, mt = g.subs[si]
            out.append((m["name"], m["lod0"], g.mats[mt], g.dlists[dl]))
    return out


# ---------------------------------------------------------------- maps (static world surfaces)
def playsurface(d):
    """-> (geom names, [(geom index, zone, 4x4 matrix, colour offset in u16 units or None)], {zone rec}, colours per record)"""
    ver, nz, npo, ng, cell, nc, nsurf = u("7i", d)
    if ver not in (3, 5):
        raise ValueError("unknown playsurface version %d" % ver)
    o = 28 + 1021 * 8 + nc * 24
    names = [basename(cstr(d, o + i * 128, 128)) for i in range(ng)]
    z = o + ng * 128
    step, ks, kc = (40, 12, 20) if ver == 3 else (28, 8, 16)
    recs = []
    for i in range(nz + npo):
        r = z + i * step
        fo, n, ncol = u("i", d, r + 4)[0], u("i", d, r + ks)[0], u("i", d, r + kc)[0]
        if n <= 0:
            continue
        if fo + n * 128 + ncol * 2 > len(d):
            raise ValueError("playsurface record %d out of range" % i)
        col = np.frombuffer(d, np.uint16, ncol, fo + n * 128)
        surf = []
        for k in range(n):
            b = fo + k * 128
            m = np.frombuffer(d, np.float32, 16, b).reshape(4, 4)
            cofs = u("i", d, b + 100)[0]
            zone, gi = (u("H", d, b + 120)[0], u("h", d, b + 96)[0]) if ver == 3 else u("Hh", d, b + 120)
            surf.append((gi, zone, m, cofs // 2, u("8f", d, b + 64)))
        recs.append((i, surf, col))
    return ver, names, recs


# ---------------------------------------------------------------- audio
def audiopkg(d):
    """-> [{names, channels, rate, samples, off, size, loop, cold}]"""
    if d[:4] != b"v1.7":
        raise ValueError("unknown audio package version %r" % d[:8])
    h = u("19i", d, 192)
    ndesc, nid, dfoot, sfoot, lip, brk, mus = h[:7]
    nh, ni, sz = h[7:10], h[10:13], h[16:19]
    o = 272
    st = d[o:o + sfoot]
    o += sfoot + mus + lip + brk
    ids = [u("HH", d, o + i * 8) for i in range(nid)]
    o += nid * 8
    offs = u("%dI" % ndesc, d, o)
    o += ndesc * 4
    desc = d[o:o + dfoot]
    o += dfoot
    idx = {}
    for t in range(3):
        if ni[t]:
            idx[t] = u("%dH" % (ni[t] + 1), d, o)
            o += 2 * (ni[t] + 1)
    hdr = {}
    for t in (0, 2):
        hdr[t] = [u("6I4i", d, o + i * sz[t]) for i in range(nh[t])]
        o += sz[t] * nh[t]

    def w(p):
        return u("H", desc, p)[0]

    def walk(di, depth=0):
        if depth > 8 or di >= len(offs):
            return
        p = offs[di]
        a = w(p)
        p += 4 + ((w(p + 4) >> 1) * 2 if a & 0x2000 else 0)
        kind = a >> 14
        els = []
        if kind == 0:
            els = [w(p)]
        else:
            n = w(p)
            p += 2
            p += {1: 0, 2: 8, 3: 2 * n}[kind]
            for _ in range(n):
                if kind == 1:
                    p += 2
                e = w(p)
                els.append(e)
                p += 4 + ((w(p + 4) >> 1) * 2 if e & 0x2000 else 0)
        for e in els:
            t, i = e >> 14, e & 0x1FFF
            if t == 3:
                yield from walk(i, depth + 1)
            else:
                yield t, i

    names = {}
    for so, di in ids:
        nm = cstr(st, so)
        try:
            hits = set(walk(di))
        except struct.error:
            hits = set()
        for k in hits:
            names.setdefault(k, []).append((len(hits), nm))
    out = []
    for t in sorted(idx):
        if t not in hdr:
            continue
        for i in range(ni[t]):
            a, b = idx[t][i], idx[t][i + 1]
            hs = hdr[t][a:b]
            if not hs:
                continue
            nm = [n for _, n in sorted(names.get((t, i), []), key=lambda x: (x[0], len(x[1])))]
            q = hs[0]
            size = q[2]
            # stereo streams share one waveform, interleaved per 32 KB; stereo loaded samples are two separate ones
            inter = len(hs) == 2 and hs[1][1] == q[1]
            out.append(dict(names=nm, ch=len(hs), rate=q[7], n=q[6], offs=[q[1]] if inter or len(hs) == 1 else [x[1] for x in hs],
                            size=size, inter=inter, loop=[q[8], q[9]] if q[9] else None, cold=t == 2, comp=q[5]))
    return out
