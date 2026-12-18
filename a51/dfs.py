"""Reader for Inevitable Engine 'XDFS' archives (.DFS index + .000/.001 data), versions 1 and 3."""
import os
import struct
from collections import namedtuple

Entry = namedtuple("Entry", "name path offset size")


def _find_ci(folder, name):
    for f in os.listdir(folder):
        if f.lower() == name.lower():
            return os.path.join(folder, f)
    return None


class Dfs:
    def __init__(self, dfs_path):
        self.path = dfs_path
        d = open(dfs_path, "rb").read()
        if d[:4] != b"SFDX":
            raise ValueError("not an XDFS index: " + dfs_path)
        ver = struct.unpack_from("<I", d, 4)[0]
        if ver == 1:
            (_sec, _split, nfiles, nsub, slen, osub, ofiles, ostr) = struct.unpack_from("<8I", d, 8)
        elif ver == 3:
            (_crc, _sec, _split, nfiles, nsub, slen, osub, ofiles, _ocrc, ostr) = struct.unpack_from("<10I", d, 8)
        else:
            raise ValueError("unsupported XDFS version %d" % ver)
        self.version = ver
        # the last part's end may be left as 0 in multi-part archives, so treat it as open-ended
        self.ends = struct.unpack_from("<%dI" % nsub, d, osub)[:-1] + (1 << 40,)
        strings = d[ostr:ostr + slen]

        def s(o):
            return strings[o:strings.index(b"\0", o)].decode("latin1")

        self.entries = []
        for i in range(nfiles):
            n1, n2, p, e, off, size = struct.unpack_from("<6I", d, ofiles + i * 24)
            self.entries.append(Entry((s(n1) + s(n2) + s(e)).upper(), s(p), off, size))
        stem = os.path.splitext(os.path.basename(dfs_path))[0]
        folder = os.path.dirname(dfs_path)
        self.parts = [_find_ci(folder, "%s.%03d" % (stem, i)) for i in range(nsub)]

    def read(self, e, limit=None):
        n = e.size if limit is None else min(e.size, limit)
        start = 0
        for end, part in zip(self.ends, self.parts):
            if e.offset < end:
                with open(part, "rb") as f:
                    f.seek(e.offset - start)
                    data = f.read(n)
                if len(data) != n:
                    raise IOError("short read: %s in %s" % (e.name, self.path))
                return data
            start = end
        raise IOError("offset outside archive: " + e.name)


def find_archives(root):
    out = []
    for dp, dn, fn in os.walk(root):
        dn.sort()
        out += [os.path.join(dp, f) for f in sorted(fn) if f.lower().endswith(".dfs")]
    return out
