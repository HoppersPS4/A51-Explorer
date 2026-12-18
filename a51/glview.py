"""Native OpenGL viewer for models (orbit) and maps (fly)."""
import ctypes
import json
import math
import struct
import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal, QElapsedTimer
from PySide6.QtGui import QColor, QImage, QMatrix4x4, QPainter, QPen, QPolygonF, QVector3D, QVector4D
from PySide6.QtOpenGL import QOpenGLBuffer, QOpenGLShader, QOpenGLShaderProgram, QOpenGLTexture
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from . import assets, formats as F

VS = """#version 120
attribute vec3 p; attribute vec2 u; attribute vec4 c; attribute vec3 n;
uniform mat4 m; uniform float lit, world; uniform vec3 eye; varying vec2 t; varying vec3 k;
void main(){ t=u; float d=.55+.45*abs(dot(normalize(n+vec3(1e-5)),normalize(eye)));
 k = lit<.5 ? vec3(1.) : world>.5 ? c.rgb*(255./128.) : vec3(d*1.1); gl_Position=m*vec4(p,1.); }"""
FS = """#version 120
varying vec2 t; varying vec3 k; uniform sampler2D s; uniform float cut, wire, op, hi;
void main(){ if(wire>.5){ gl_FragColor = hi>.5 ? vec4(1.,.25,.6,1.) : vec4(.55,.85,.75,1.); return; }
 vec4 c=texture2D(s,t); if(c.a<cut) discard; vec3 o=c.rgb*k;
 if(hi>.5) o=mix(o,vec3(1.,.15,.55),.55)+vec3(.12,0.,.06);
 gl_FragColor=vec4(o, op>.5 ? 1. : max(c.a,hi*.5)); }"""
STRIDE = 28
DEPTH, BLEND, CULL, TRIS, COLOR_BIT, DEPTH_BIT = 0x0B71, 0x0BE2, 0x0B44, 4, 0x4000, 0x0100
ALPHA_TYPES = {2, 5, 6, 7, 8, 9}
_gl = ctypes.WinDLL("opengl32")


def cluster(marks, reach=500.0):
    """merge differing pieces that sit close together: [{pos, n, names}]"""
    out = []
    for x, y, z, name in marks:
        best = min(out, key=lambda c: math.dist(c["mid"], (x, y, z)), default=None)
        if best is None or math.dist(best["mid"], (x, y, z)) > reach:
            best = dict(mid=[x, y, z], top=y, n=0, names={})
            out.append(best)
        k = best["n"] = best["n"] + 1
        best["mid"] = [m + (p - m) / k for m, p in zip(best["mid"], (x, y, z))]
        best["top"] = max(best["top"], y)
        best["names"][name] = best["names"].get(name, 0) + 1
    return [dict(pos=(c["mid"][0], c["top"], c["mid"][2]), n=c["n"], names=c["names"]) for c in out]


def load_scene(v, ref, is_map, other):
    """worker side: geometry plus decoded textures"""
    d = assets.world(v, *ref, other) if is_map else assets.model(v, *ref)
    n = struct.unpack_from("<I", d)[0]
    meta = json.loads(d[4:4 + n])
    body = d[4 + n:]
    V = assets.get(v)
    tex = {}
    for g in meta["groups"]:
        g["key"] = tuple(g["tex"]) if g["tex"] else None
        if g["key"] and g["key"] not in tex:
            im = F.bitmap(V.read(*g["key"]))
            tex[g["key"]] = QImage(im.tobytes(), im.shape[1], im.shape[0], im.shape[1] * 4, QImage.Format_RGBA8888).copy()
    pos = np.frombuffer(body, assets.VERT)["p"]
    if len(pos):
        q = 1.0 if is_map else 0.0  # ignore far-off strays when framing a map
        lo, hi = np.percentile(pos[::max(1, len(pos) // 20000)], [q, 100 - q], axis=0)
    else:
        lo, hi = np.zeros(3), np.ones(3)
    return dict(meta=meta, body=body, tex=tex, lo=lo.tolist(), hi=hi.tolist(), n=len(pos), map=is_map, marks=cluster(meta.pop("marks", [])))


class GLView(QOpenGLWidget):
    moved = Signal()

    def __init__(self, opts):
        super().__init__()
        self.opts = opts
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumSize(200, 200)
        self.scene = self.pending = None
        self.name = ""
        self.error = ""
        self.prog = self.buf = None
        self.tex = {}
        self.marks, self.focus = [], None  # marks: [(cluster, True when the pieces exist in this build)]
        self.cam = dict(x=0.0, y=0.0, z=0.0, yaw=0.6, pitch=-0.2, d=100.0)
        self.size_ = 100.0
        self.keys = set()
        self.last = None
        self.timer = QTimer(self, interval=15, timeout=self.fly)
        self.clock = QElapsedTimer()

    # ---- scene
    def set_scene(self, scene, name, cam=None):
        self.scene = self.pending = scene
        self.name = name
        if scene:
            lo, hi = scene["lo"], scene["hi"]
            self.size_ = max(1.0, math.dist(lo, hi))
            if cam:
                self.cam = dict(cam)
            else:
                self.frame()
        self.update()

    def frame(self):
        s, c = self.scene, self.cam
        c["x"], c["y"], c["z"] = ((a + b) / 2 for a, b in zip(s["lo"], s["hi"]))
        c.update(yaw=0.6, pitch=-0.7 if s["map"] else -0.2, d=self.size_ * 1.15)
        if s["map"]:
            f = self.axes()[2]
            for k, a in zip("xyz", f):
                c[k] -= a * self.size_ * 0.5
        self.update()

    # ---- GL
    def initializeGL(self):
        p = QOpenGLShaderProgram(self.context())
        ok = p.addShaderFromSourceCode(QOpenGLShader.Vertex, VS) and p.addShaderFromSourceCode(QOpenGLShader.Fragment, FS)
        for i, a in enumerate(("p", "u", "c", "n")):
            p.bindAttributeLocation(a, i)
        if not (ok and p.link()):
            self.error = p.log()
        self.prog = p
        white = QImage(1, 1, QImage.Format_RGBA8888)
        white.fill(0xFFA0A0A0)
        self.white = QOpenGLTexture(white)
        self.context().aboutToBeDestroyed.connect(self.cleanup)

    def cleanup(self):
        self.makeCurrent()
        for t in self.tex.values():
            t.destroy()
        self.tex = {}
        if self.buf:
            self.buf.destroy()
            self.buf = None
        self.doneCurrent()

    def upload(self):
        s, self.pending = self.pending, None
        for t in self.tex.values():
            t.destroy()
        self.tex = {}
        if self.buf:
            self.buf.destroy()
        self.buf = QOpenGLBuffer(QOpenGLBuffer.VertexBuffer)
        self.buf.create()
        self.buf.bind()
        self.buf.allocate(s["body"], len(s["body"]))
        self.buf.release()
        for k, im in s["tex"].items():
            t = QOpenGLTexture(im)
            t.setWrapMode(QOpenGLTexture.Repeat)
            t.setMinMagFilters(QOpenGLTexture.LinearMipMapLinear, QOpenGLTexture.Linear)
            self.tex[k] = t

    def axes(self):
        y, p = self.cam["yaw"], self.cam["pitch"]
        cy, sy, cp, sp = math.cos(y), math.sin(y), math.cos(p), math.sin(p)
        return (cy, 0.0, -sy), (sy * sp, cp, cy * sp), (-sy * cp, sp, -cy * cp)

    def paintGL(self):
        f = self.context().functions()
        f.glClearColor(0.10, 0.125, 0.15, 1)
        f.glDepthMask(True)
        f.glClear(COLOR_BIT | DEPTH_BIT)
        if self.pending:
            self.upload()
        s = self.scene
        if not s or not self.buf or not s["n"] or self.error:
            return
        o, c, (_, _, fw) = self.opts, self.cam, self.axes()
        here = QVector3D(c["x"], c["y"], c["z"])
        look = QVector3D(*fw)
        eye = here if s["map"] else here - look * c["d"]
        near, far = (5.0, self.size_ * 4) if s["map"] else (c["d"] * 0.01, c["d"] * 10 + self.size_ * 4)
        m = QMatrix4x4()
        m.perspective(63, self.width() / max(1, self.height()), near, far)
        m.lookAt(eye, eye + look, QVector3D(*self.axes()[1]))
        p = self.prog
        p.bind()
        p.setUniformValue("m", m)
        p.setUniformValue("eye", QVector3D(-fw[0], -fw[1] + 0.3, -fw[2]))
        for k, v in (("lit", o["lit"]), ("world", s["map"]), ("wire", o["wire"]), ("s", None)):
            p.setUniformValue1i(k, 0) if v is None else p.setUniformValue1f(k, float(v))
        self.buf.bind()
        for i, (ty, off, n) in enumerate(((0x1406, 0, 3), (0x1406, 12, 2), (0x1401, 20, 4), (0x1400, 24, 4))):
            p.enableAttributeArray(i)
            p.setAttributeBuffer(i, ty, off, n, STRIDE)
        f.glEnable(DEPTH)
        f.glFrontFace(0x0900)
        f.glCullFace(0x0405)
        f.glBlendFunc(0x0302, 0x0303)
        f.glActiveTexture(0x84C0)
        _gl.glPolygonMode(0x0408, 0x1B01 if o["wire"] else 0x1B02)
        for blend in (False, True):
            f.glEnable(BLEND) if blend else f.glDisable(BLEND)
            f.glDepthMask(not blend)
            for g in s["meta"]["groups"]:
                if (g["type"] in ALPHA_TYPES) != blend or not (g["lod0"] or o["lods"]):
                    continue
                self.tex.get(g["key"], self.white).bind()
                p.setUniformValue1f("op", 0.0 if blend else 1.0)
                p.setUniformValue1f("cut", 0.5 if g["flags"] & 0x100 else 0.0)
                p.setUniformValue1f("hi", 1.0 if g.get("uniq") and o["diff"] else 0.0)
                f.glEnable(CULL) if s["map"] and o["cull"] and not g["flags"] & 1 else f.glDisable(CULL)
                f.glDrawArrays(TRIS, g["start"], g["count"])
        f.glDepthMask(True)
        f.glDisable(CULL)
        f.glDisable(BLEND)
        _gl.glPolygonMode(0x0408, 0x1B02)
        for i in range(4):
            p.disableAttributeArray(i)
        self.buf.release()
        p.release()
        if s["map"] and o["arrows"] and self.marks:
            self.arrows(m)

    def arrows(self, m):
        """screen-sized arrows drawn over everything, so they show through walls"""
        w, h = self.width(), self.height()
        todo = []
        for c, here in self.marks:
            q = m.map(QVector4D(*c["pos"], 1.0))
            if q.w() > 1 and abs(q.x()) < q.w() * 1.05 and abs(q.y()) < q.w() * 1.1:
                todo.append((c is not self.focus, q.w(), (q.x() / q.w() + 1) * w / 2, (1 - q.y() / q.w()) * h / 2, c, here))
        todo.sort(key=lambda a: a[:2])  # selected one first, then nearest
        keep = []
        for plain, dist, x, y, c, here in todo:  # arrows that would overlap share one; they split up as you get closer
            near = next((q for q in keep if plain and q[0] and q[5] == here and abs(q[2] - x) < 30 and abs(q[3] - y) < 52), None)
            if near:
                near[6] += c["n"]
            else:
                keep.append([plain, dist, x, y, c, here, c["n"]])
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        f = p.font()
        f.setBold(True)
        f.setPixelSize(12)
        p.setFont(f)
        red, dark = QColor(255, 35, 35), QColor(20, 0, 0, 230)
        for plain, dist, x, y, c, here, count in reversed(keep):
            k = 1.5 if not plain else max(0.6, min(1.15, 4500 / dist))
            shape = QPolygonF([QPointF(x + a * k, y + b * k) for a, b in ((0, 0), (-12, -15), (-5, -15), (-5, -36), (5, -36), (5, -15), (12, -15))])
            col = QColor(255, 225, 60) if not plain else red
            p.setPen(QPen(dark if here else col, 1.5 if here else 2.5))
            p.setBrush(col if here else QColor(20, 0, 0, 120))
            p.drawPolygon(shape)
            text = str(count) if count > 1 else ""
            if not plain:
                top = sorted(c["names"].items(), key=lambda a: -a[1])
                text = ("Only here: " if here else "Missing here: ") + ", ".join(a + (" ×%d" % b if b > 1 else "") for a, b in top[:3]) + (", …" if len(top) > 3 else "")
            if text:
                r = p.fontMetrics().boundingRect(text)
                box = QRectF(0, 0, r.width() + 10, 17)
                box.moveCenter(QPointF(x, y - 36 * k - 11))
                box.moveLeft(max(2.0, min(box.left(), w - box.width() - 2)))
                box.moveTop(max(2.0, box.top()))
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(0, 0, 0, 190))
                p.drawRoundedRect(box, 3, 3)
                p.setPen(QColor(255, 255, 255) if plain else col)
                p.drawText(box, Qt.AlignCenter, text)
        p.end()

    def look_at(self, pos, dist=1300.0):
        self.cam["pitch"] = -0.75
        for a, v, t in zip("xyz", self.axes()[2], pos):
            self.cam[a] = t - v * dist

    # ---- input
    def changed(self):
        self.update()
        self.moved.emit()

    def mousePressEvent(self, e):
        self.last = e.position()

    def mouseReleaseEvent(self, e):
        self.last = None

    def mouseMoveEvent(self, e):
        if self.last is None or not self.scene:
            return
        d = e.position() - self.last
        self.last = e.position()
        c = self.cam
        if e.buttons() & (Qt.RightButton | Qt.MiddleButton):
            r, u, _ = self.axes()
            k = (self.size_ * 0.5 if self.scene["map"] else c["d"] * 1.2) / max(1, self.height())
            for a, ri, ui in zip("xyz", r, u):
                c[a] += (-d.x() * ri + d.y() * ui) * k
        else:
            c["yaw"] -= d.x() * 0.006
            c["pitch"] = max(-1.55, min(1.55, c["pitch"] - d.y() * 0.006))
        self.changed()

    def wheelEvent(self, e):
        if not self.scene:
            return
        n, c = e.angleDelta().y() / 120, self.cam
        if self.scene["map"]:
            for a, v in zip("xyz", self.axes()[2]):
                c[a] += v * n * self.size_ * 0.02
        else:
            c["d"] *= math.exp(-n * 0.12)
        self.changed()
        e.accept()

    KEYS = {Qt.Key_W, Qt.Key_A, Qt.Key_S, Qt.Key_D, Qt.Key_Q, Qt.Key_E}

    def keyPressEvent(self, e):
        if e.key() in self.KEYS and self.scene:
            if not e.isAutoRepeat():
                self.keys.add(e.key())
                if not self.timer.isActive():
                    self.clock.start()
                    self.timer.start()
        elif e.key() == Qt.Key_Shift:
            self.keys.add(e.key())
        else:
            super().keyPressEvent(e)

    def keyReleaseEvent(self, e):
        if not e.isAutoRepeat():
            self.keys.discard(e.key())

    def focusOutEvent(self, e):
        self.keys.clear()
        super().focusOutEvent(e)

    def fly(self):
        if not self.keys & self.KEYS:
            self.timer.stop()
            return
        dt = min(0.1, self.clock.restart() / 1000)
        step = (900 if self.scene["map"] else self.cam["d"] * 0.6) * dt * (4 if Qt.Key_Shift in self.keys else 1)
        r, _, fw = self.axes()
        for key, ax, sg in ((Qt.Key_W, fw, 1), (Qt.Key_S, fw, -1), (Qt.Key_D, r, 1), (Qt.Key_A, r, -1), (Qt.Key_E, (0, 1, 0), 1), (Qt.Key_Q, (0, 1, 0), -1)):
            if key in self.keys:
                for a, v in zip("xyz", ax):
                    self.cam[a] += v * sg * step
        self.changed()
