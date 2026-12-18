"""The user's list of builds, saved in builds.json next to explorer.py. Nothing here writes to a game folder."""
import hashlib
import json
import os
import uuid
from collections import namedtuple

from . import dfs

FILE = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "builds.json"))
Build = namedtuple("Build", "name path")

VERSIONS = {}  # id -> Build
last = []      # ids of the two builds compared last


def load():
    """read builds.json; an unreadable file is kept as builds.json.bad rather than overwritten"""
    VERSIONS.clear()
    last.clear()
    try:
        with open(FILE, encoding="utf-8") as f:
            d = json.load(f)
        for b in d["builds"]:
            if not all(isinstance(b[k], str) for k in ("id", "name", "path")) or not b["id"].isalnum():
                raise ValueError("bad entry")
            VERSIONS[b["id"]] = Build(b["name"], b["path"])
        last.extend(v for v in d.get("last", []) if v in VERSIONS)
    except FileNotFoundError:
        pass
    except (ValueError, KeyError, TypeError, AttributeError):
        VERSIONS.clear()
        last.clear()
        os.replace(FILE, FILE + ".bad")


def save():
    d = dict(builds=[dict(id=v, **b._asdict()) for v, b in VERSIONS.items()], last=list(last))
    with open(FILE + ".tmp", "w", encoding="utf-8") as f:
        json.dump(d, f, indent=2, ensure_ascii=False)
    os.replace(FILE + ".tmp", FILE)


def root(v):
    return VERSIONS[v].path


def _has_cnf(folder):
    try:
        return any(f.lower() == "system.cnf" for f in os.listdir(folder))
    except OSError:
        return False


def find(folder):
    """build folders at this path: the folder itself, or else the builds directly inside it"""
    if _has_cnf(folder) or any(f.lower().endswith(".dfs") for f in os.listdir(folder)):
        hits = [folder]
    else:
        hits = [p for p in (os.path.join(folder, f) for f in sorted(os.listdir(folder))) if os.path.isdir(p) and _has_cnf(p)]
    return [os.path.normpath(p) for p in hits if _has_xdfs(p)]


def _has_xdfs(folder):
    for p in dfs.find_archives(folder):
        with open(p, "rb") as f:
            if f.read(4) == b"SFDX":
                return True
    return False


def owner(path):
    """id of the build already using this folder, or None"""
    key = os.path.normcase(os.path.realpath(path))
    return next((v for v, b in VERSIONS.items() if os.path.normcase(os.path.realpath(b.path)) == key), None)


def add(path):
    """add one build folder and return its id; a folder already listed keeps its entry"""
    v = owner(path)
    if v:
        return v
    v = uuid.uuid4().hex[:12]
    VERSIONS[v] = Build(os.path.basename(path) or path, path)
    return v


def fingerprint(v):
    """changes when any file of the build does, so a stale index is noticed"""
    h = hashlib.sha1()
    top = root(v)
    for dp, dn, fn in os.walk(top):
        dn.sort()
        for f in sorted(fn):
            s = os.stat(os.path.join(dp, f))
            h.update(("%s|%d|%d\n" % (os.path.relpath(os.path.join(dp, f), top), s.st_size, int(s.st_mtime))).encode("utf-8", "surrogatepass"))
    return h.hexdigest()


load()
