"""A51-Explorer: one-to-one comparison of two Area 51 (PS2) builds. Standalone desktop app.
Run:  python explorer.py      The game folders are only ever read."""
import html
import math
import multiprocessing as mp
import os
import sys

from PySide6.QtCore import QAbstractTableModel, QBuffer, QByteArray, QIODevice, QModelIndex, QObject, QRunnable, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QKeySequence, QPainter, QPixmap, QShortcut, QSurfaceFormat
from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QFileDialog, QGridLayout, QInputDialog,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QRadioButton,
                               QScrollArea, QSizePolicy, QSplitter, QStackedWidget, QTabBar, QTableView, QToolButton, QVBoxLayout, QWidget)

from a51 import assets, audio, compare, formats as F, versions
from a51.glview import GLView, load_scene

COL = {"a": "#e7a94c", "b": "#62b6d9", "c": "#e0829a", "s": "#8d9aa3"}
TABS = [("textures", "Textures"), ("audio", "Audio"), ("models", "Models"), ("maps", "Maps"), ("files", "Other files")]
STYLE = """
QWidget{background:#12161a;color:#dfe6ea;font-size:13px}
QPushButton,QComboBox,QLineEdit{background:#1a2026;border:1px solid #2c353d;border-radius:4px;padding:5px 10px}
QPushButton:hover,QComboBox:hover{border-color:#8d9aa3} QPushButton:checked{background:#dfe6ea;color:#12161a}
QPushButton:disabled{color:#56616a} QPushButton:focus,QLineEdit:focus,QComboBox:focus{border-color:#62b6d9}
QComboBox QAbstractItemView{background:#1a2026;selection-background-color:#2d3b46}
QTabBar::tab{padding:8px 16px;background:#12161a;border-bottom:2px solid transparent} QTabBar::tab:selected{border-bottom-color:#dfe6ea}
QTableView{border:1px solid #2c353d;gridline-color:transparent;selection-background-color:#2d3b46;selection-color:#ffffff}
QRadioButton::indicator,QCheckBox::indicator{width:13px;height:13px;border:1px solid #8d9aa3;background:#1a2026}
QRadioButton::indicator{border-radius:7px} QCheckBox::indicator{border-radius:3px}
QRadioButton::indicator:checked,QCheckBox::indicator:checked{background:#62b6d9;border-color:#62b6d9}
QPlainTextEdit,QScrollArea{border:1px solid #2c353d} QSplitter::handle{background:#2c353d}
"""


# ---------------------------------------------------------------- background work
class Signals(QObject):
    done = Signal(object, object, str)


class Job(QRunnable):
    def __init__(self, token, fn, slot):
        super().__init__()
        self.token, self.fn = token, fn
        self.sig = Signals()
        self.sig.done.connect(slot)

    def run(self):
        try:
            out, err = self.fn(), ""
        except Exception as ex:
            out, err = None, "%s: %s" % (type(ex).__name__, ex)
        try:
            self.sig.done.emit(self.token, out, err)
        except RuntimeError:
            pass  # window already closed


# ---------------------------------------------------------------- build picker
class Picker(QDialog):
    """choose the two builds to compare, and manage the saved list of build folders"""

    def __init__(self, parent=None, a=None, b=None):
        super().__init__(parent)
        self.setWindowTitle("A51-Explorer: choose two builds")
        self.resize(720, 460)
        self.locked = {a, b} - {None}  # open in the main window behind this dialog
        self.renamed, self.procs = False, []
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 20, 24, 20)
        v.setSpacing(12)
        self.area = QScrollArea(widgetResizable=True)
        v.addWidget(self.area, 1)
        self.note = QLabel(wordWrap=True)
        v.addWidget(self.note)
        h = QHBoxLayout()
        self.plus = QPushButton("Add build folder…", autoDefault=False)
        self.plus.setToolTip("Pick an extracted disc, or a folder that holds several of them")
        self.plus.clicked.connect(self.add)
        self.go = QPushButton("Compare these two", default=True)
        self.go.clicked.connect(self.start)
        h.addWidget(self.plus)
        h.addStretch()
        h.addWidget(self.go)
        v.addLayout(h)
        self.timer = QTimer(self, interval=200, timeout=self.poll)
        self.fill(*((a, b) if a else (versions.last + [None, None])[:2]))

    def fill(self, a, b):
        """rebuild the rows; a side without a usable choice gets the first free build"""
        ok = [v for v, x in versions.VERSIONS.items() if os.path.isdir(x.path)]
        a = a if a in ok else next((v for v in ok if v != b), None)
        b = b if b in ok and b != a else next((v for v in reversed(ok) if v != a), None)
        box = QWidget()
        g = QGridLayout(box)
        g.setContentsMargins(14, 10, 14, 10)
        g.setHorizontalSpacing(18)
        g.setColumnStretch(2, 1)
        self.groups = []
        for col, side in enumerate("AB"):
            t = QLabel(side)
            t.setStyleSheet("font-size:17px;font-weight:600;color:" + COL[side.lower()])
            g.addWidget(t, 0, col)
            self.groups.append(QButtonGroup(box))
        for i, (v, x) in enumerate(versions.VERSIONS.items(), 1):
            for col, cur in enumerate((a, b)):
                r = QRadioButton()
                r.setAccessibleName("Build %s: %s" % ("AB"[col], x.name))
                r.setProperty("v", v)
                r.setChecked(v == cur)
                r.setEnabled(v in ok)
                self.groups[col].addButton(r)
                g.addWidget(r, i, col)
            t = QLabel("%s<br><span style='color:%s'>%s%s</span>" % (
                html.escape(x.name), COL["s"], html.escape(x.path), "" if v in ok else "<br><span style='color:%s'>Folder not found</span>" % COL["c"]), wordWrap=True)
            g.addWidget(t, i, 2)
            q = QToolButton(text="Edit", popupMode=QToolButton.InstantPopup)
            m = QMenu(q)
            m.addAction("Rename…", lambda v=v: self.rename(v))
            for label, f in (("Change folder…", self.move_), ("Remove from list", self.remove)):
                act = m.addAction(label, lambda v=v, f=f: f(v))
                act.setEnabled(v not in self.locked)
            q.setMenu(m)
            g.addWidget(q, i, 3)
        if not versions.VERSIONS:
            t = QLabel("No builds yet. Add the folder of each extracted Area 51 disc you want to compare.\nThe list is saved for next time.", wordWrap=True)
            g.addWidget(t, 1, 0, 1, 4)
        g.setRowStretch(len(versions.VERSIONS) + 2, 1)
        for grp in self.groups:
            grp.buttonToggled.connect(self.check)
        self.area.setWidget(box)
        self.check()

    def choice(self):
        return tuple(b.property("v") if b else None for b in (g.checkedButton() for g in self.groups))

    def check(self, *_):
        a, b = self.choice()
        self.go.setEnabled(bool(a and b and a != b))
        self.note.setText("" if self.go.isEnabled() else "Pick two different builds." if a and b else "Two builds are needed for a comparison.")

    # ---- the saved list
    def store(self):
        try:
            versions.save()
        except OSError as ex:
            QMessageBox.warning(self, "Save builds", "The build list could not be saved: %s" % ex)

    def ask_folder(self, title, at):
        """build folders at the place the user picks; empty when cancelled or nothing usable is there"""
        p = QFileDialog.getExistingDirectory(self, title, at)
        if not p:
            return []
        try:
            hits = versions.find(p)
        except OSError as ex:
            QMessageBox.warning(self, title, "That folder could not be read: %s" % ex)
            return []
        if not hits:
            QMessageBox.information(self, title, "No Area 51 build was found there.\n\nPick the folder that holds SYSTEM.CNF and the .DFS files. "
                                    "Disc images (.iso) have to be extracted first.")
        return hits

    def near(self):
        paths = [os.path.dirname(x.path) for x in versions.VERSIONS.values()]
        return next((p for p in reversed(paths) if os.path.isdir(p)), "")

    def add(self):
        self.add_folders(self.ask_folder("Add build folder", self.near()))

    def add_folders(self, hits):
        if not hits:
            return
        n, (a, b) = len(versions.VERSIONS), self.choice()
        try:
            for p in hits:
                versions.add(p)
        except OSError as ex:
            QMessageBox.warning(self, "Add build folder", "That folder could not be read: %s" % ex)
        self.store()
        self.fill(a, b)
        if len(versions.VERSIONS) == n:
            self.note.setText("Already in the list.")

    def rename(self, v):
        x = versions.VERSIONS[v]
        name, ok = QInputDialog.getText(self, "Rename build", "Name", text=x.name)
        if ok and name.strip():
            versions.VERSIONS[v] = x._replace(name=name.strip())
            self.renamed = True
            self.store()
            self.fill(*self.choice())

    def move_(self, v):
        hits = self.ask_folder("Change folder", os.path.dirname(versions.root(v)))
        if not hits:
            return
        if len(hits) > 1:
            return QMessageBox.information(self, "Change folder", "That folder holds several builds. Pick one of them.")
        if versions.owner(hits[0]) not in (None, v):
            return QMessageBox.information(self, "Change folder", "That folder is already in the list.")
        versions.VERSIONS[v] = versions.VERSIONS[v]._replace(path=hits[0])
        self.store()
        self.fill(*self.choice())

    def remove(self, v):
        a, b = self.choice()
        del versions.VERSIONS[v]
        versions.last[:] = [x for x in versions.last if x != v]
        assets.forget(v)
        self.store()
        self.fill(a, b)

    # ---- reading the builds
    def busy(self, on):
        for w in (self.area, self.plus, self.go):
            w.setEnabled(not on)

    def start(self):
        todo = [v for v in self.choice() if not assets.index_path(v)]
        if not todo:
            return self.finish()
        self.busy(True)
        self.note.setText("Reading the game files. This happens once per build and takes about a minute…")
        for v in todo:
            p = mp.Process(target=assets.build, args=(v,), daemon=True)
            p.start()
            self.procs.append(p)
        self.timer.start()

    def finish(self):
        versions.last[:] = self.choice()
        self.store()
        self.accept()

    def poll(self):
        if any(p.is_alive() for p in self.procs):
            return
        self.timer.stop()
        bad = any(p.exitcode for p in self.procs)
        self.procs = []
        self.busy(False)
        self.check()
        if bad or not all(assets.index_path(v) for v in self.choice()):
            self.note.setText("Could not read that build. Check that its folder is complete.")
        else:
            self.finish()

    def done(self, r):
        self.timer.stop()
        for p in self.procs:
            p.terminate()
        super().done(r)

# ---------------------------------------------------------------- list
class Rows(QAbstractTableModel):
    TEXT = {"a": "only in A", "b": "only in B", "c": "changed", "s": "identical"}

    def __init__(self):
        super().__init__()
        self.rows = []

    def set(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, p=QModelIndex()):
        return 0 if p.isValid() else len(self.rows)

    def columnCount(self, p=QModelIndex()):
        return 2

    def data(self, i, role=Qt.DisplayRole):
        r = self.rows[i.row()]
        if role == Qt.DisplayRole:
            return r.name if i.column() == 0 else self.TEXT[r.status] + (", renamed" if r.twin else "")
        if role == Qt.ToolTipRole:
            return r.name
        if role == Qt.ForegroundRole and i.column() == 1:
            return QColor(COL[r.status])


# ---------------------------------------------------------------- content widgets
class Wave(QWidget):
    seek = Signal(float)

    def __init__(self, color):
        super().__init__()
        self.setMinimumHeight(160)
        self.color, self.pcm, self.pos = QColor(color), None, 0.0

    def set(self, pcm):
        self.pcm, self.pos = pcm, 0.0
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QColor("#1a2026"))
        if self.pcm is None or not len(self.pcm):
            return
        n, c = self.pcm.shape
        p.setPen(self.color)
        for k in range(c):
            mid, half = h * (k + 0.5) / c, h / c / 2
            for x in range(w):
                s = self.pcm[x * n // w:max(x * n // w + 1, (x + 1) * n // w), k]
                if len(s):
                    p.drawLine(x, int(mid - s.max() / 32768 * half), x, int(mid - s.min() / 32768 * half))
        p.setPen(QColor("#ffffff"))
        p.drawLine(int(self.pos * w), 0, int(self.pos * w), h)

    def mousePressEvent(self, e):
        self.seek.emit(max(0.0, min(1.0, e.position().x() / max(1, self.width()))))


class AudioBox(QWidget):
    started = Signal()

    def __init__(self, color):
        super().__init__()
        v = QVBoxLayout(self)
        self.wave = Wave(color)
        self.play, self.save, self.time = QPushButton("Play"), QPushButton("Save WAV…"), QLabel()
        self.names = QLabel()
        self.names.setWordWrap(True)
        h = QHBoxLayout()
        for w in (self.play, self.save, self.time):
            h.addWidget(w)
        h.addStretch()
        v.addWidget(self.wave)
        v.addLayout(h)
        v.addWidget(self.names)
        v.addStretch()
        self.play.clicked.connect(self.toggle)
        self.save.clicked.connect(self.store)
        self.wave.seek.connect(self.jump)
        self.timer = QTimer(self, interval=40, timeout=self.poll)
        self.sink = self.buf = self.pcm = None
        self.volume, self.rate, self.base, self.title, self.data = 1.0, 1, 0, "", b""

    def load(self, q, pcm, title):
        self.clear()
        self.title, self.pcm, self.rate = title, pcm, max(1, q["rate"])
        self.data = audio.wav(pcm, self.rate)
        self.wave.set(pcm)
        self.names.setText("Also used by: " + ", ".join(q["names"][1:15]) if len(q["names"]) > 1 else "")
        self.tick()

    def clear(self):
        self.stop()
        self.base, self.pcm = 0, None
        self.wave.set(None)

    def stop(self):
        self.timer.stop()
        if self.sink:
            self.sink.stop()
            self.sink.deleteLater()
            self.buf.close()
            self.buf.deleteLater()
        self.sink = self.buf = None
        self.play.setText("Play")

    def frame(self):
        """current position in samples"""
        n = self.base + (int(self.sink.processedUSecs() * self.rate / 1e6) if self.sink else 0)
        return min(n, len(self.pcm)) if self.pcm is not None else 0

    def start(self, at):
        self.stop()
        dev, fmt = QMediaDevices.defaultAudioOutput(), QAudioFormat()
        if dev.isNull():
            self.names.setText("No sound output device was found.")
            return
        fmt.setSampleRate(self.rate)
        fmt.setChannelCount(self.pcm.shape[1])
        fmt.setSampleFormat(QAudioFormat.Int16)
        self.base = at
        self.buf = QBuffer(self)
        self.buf.setData(QByteArray(self.pcm[at:].tobytes()))
        self.buf.open(QIODevice.ReadOnly)
        self.sink = QAudioSink(dev, fmt, self)
        self.sink.setVolume(self.volume)
        self.started.emit()
        self.sink.start(self.buf)
        if self.sink.error().name != "NoError":
            self.names.setText("Playback failed: %s" % self.sink.error().name)
            return self.stop()
        self.play.setText("Pause")
        self.timer.start()

    def playing(self):
        return self.sink is not None

    def pause(self):
        self.base = self.frame()
        self.stop()
        self.tick()

    def toggle(self):
        if self.playing():
            self.pause()
        elif self.pcm is not None:
            self.start(self.base if self.base < len(self.pcm) else 0)

    def jump(self, f):
        if self.pcm is None:
            return
        at = int(f * len(self.pcm))
        if self.playing():
            self.start(at)
        else:
            self.base = at
        self.tick()

    def poll(self):
        if self.sink and self.sink.state().name == "IdleState" and self.buf.atEnd():
            self.stop()
            self.base = 0
        self.tick()

    def tick(self):
        n = len(self.pcm) if self.pcm is not None else 0
        self.time.setText("%.2f / %.2f s" % (self.frame() / self.rate, n / self.rate))
        self.wave.pos = self.frame() / n if n else 0
        self.wave.update()

    def store(self):
        name = "".join(c if c.isalnum() else "_" for c in self.title) + ".wav"
        path, _ = QFileDialog.getSaveFileName(self, "Save sound", name, "WAV (*.wav)")
        if path:
            try:
                with open(path, "wb") as f:
                    f.write(self.data)
            except OSError as ex:
                QMessageBox.warning(self, "Save sound", "Could not save: %s" % ex)


class TexBox(QScrollArea):
    def __init__(self):
        super().__init__()
        self.lab = QLabel(alignment=Qt.AlignCenter)
        self.setWidget(self.lab)
        self.setAlignment(Qt.AlignCenter)
        self.im = None

    def show_(self, im, zoom, alpha):
        self.im = im
        if im is None:
            return
        a = im if alpha else im.copy()
        if not alpha:
            a[..., 3] = 255
        h, w = a.shape[:2]
        q = QImage(a.tobytes(), w, h, w * 4, QImage.Format_RGBA8888)
        out = QPixmap(w * zoom, h * zoom)
        out.fill(QColor("#20272d"))
        p = QPainter(out)
        if alpha:
            for y in range(0, h * zoom, 10):
                for x in range((y // 10 % 2) * 10, w * zoom, 20):
                    p.fillRect(x, y, 10, 10, QColor("#39434b"))
        p.drawImage(out.rect(), q)
        p.end()
        self.lab.setPixmap(out)
        self.lab.resize(out.size())


# ---------------------------------------------------------------- one side of the comparison
class Pane(QWidget):
    def __init__(self, side, win):
        super().__init__()
        self.side, self.win, self.token, self.item, self.fresh = side, win, 0, None, False
        v = QVBoxLayout(self)
        v.setContentsMargins(6, 6, 6, 6)
        self.title = QLabel()
        self.title.setStyleSheet("font-weight:600;font-size:14px;color:" + COL[side])
        self.pick = QComboBox()
        self.pick.activated.connect(lambda _: win.override(side, self.pick.currentText()))
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setStyleSheet("color:#8d9aa3")
        self.info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.info.setMinimumSize(1, 54)
        self.info.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.info.setAlignment(Qt.AlignTop)
        self.variant = QComboBox()
        self.variant.activated.connect(lambda i: self.load(i))
        self.stack = QStackedWidget()
        self.msg = QLabel(alignment=Qt.AlignCenter)
        self.msg.setWordWrap(True)
        for c in (self.pick, self.variant):
            c.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            c.setMinimumContentsLength(12)
        self.tex, self.gl, self.aud, self.txt = TexBox(), GLView(win.opts), AudioBox(COL[side]), QPlainTextEdit(readOnly=True)
        self.txt.setFont(QFont("Consolas", 10))
        for w in (self.msg, self.tex, self.gl, self.aud, self.txt):
            self.stack.addWidget(w)
        for w in (self.title, self.pick, self.info, self.variant):
            v.addWidget(w)
        v.addWidget(self.stack, 1)

    def say(self, t):
        self.msg.setText(t)
        self.stack.setCurrentWidget(self.msg)

    def show_item(self, item, note, empty):
        self.item, self.note = item, note
        self.aud.clear()
        self.variant.setVisible(bool(item) and len(item["r"]) > 1)
        self.info.setText("")
        if not item:
            self.token += 1
            self.fresh = False
            self.win.update_marks()
            return self.say(empty)
        self.variant.clear()
        for i in range(len(item["r"])):
            self.variant.addItem("Variant %d of %d  %s" % (i + 1, len(item["r"]), item["f"][i] if i < len(item["f"]) else ""))
        w = item["w"]
        self.base = "%s%.1f KB\nIn: %s%s%s" % (item["i"] + ", " if item["i"] else "", item["s"] / 1024, ", ".join(w[:4]),
                                              " and %d more" % (len(w) - 4) if len(w) > 4 else "", "\n" + note if note else "")
        self.info.setText(self.base)
        self.win.level()
        self.load(0)

    def load(self, i):
        self.token += 1
        item, tab, v, ref = self.item, self.win.tab, self.win.builds[self.side], self.item["r"][i]
        if item["n"].endswith(".PSS"):
            return self.say("PS2 movie. Listed for comparison only; this tool does not play video.")
        if tab in ("models", "maps"):
            o = self.win.items["b" if self.side == "a" else "a"]
            other = (self.win.builds["b" if self.side == "a" else "a"], *o["r"][0]) if tab == "maps" and o else None
            fn = lambda: load_scene(v, ref, tab == "maps", other)
        elif tab == "textures":
            fn = lambda: F.bitmap(assets.get(v).read(*ref))
        elif tab == "audio":
            fn = lambda: audio.decode(assets.get(v).read(*ref[:2]), ref[2])
        else:
            fn = lambda: assets.file_preview(v, *ref)
        self.fresh = False
        self.win.update_marks()
        self.say("Loading…")
        self.job = Job((self.token, tab, item["n"]), fn, self.loaded)
        self.job.setAutoDelete(False)
        QThreadPool.globalInstance().start(self.job)

    def loaded(self, token, out, err):
        n, tab, name = token
        if n != self.token:
            return
        if err:
            return self.say("Could not load this file.\n" + err)
        if tab == "textures":
            self.tex.show_(out, self.win.zoom, self.win.alpha)
            self.stack.setCurrentWidget(self.tex)
        elif tab == "audio":
            self.aud.load(*out, "%s %s" % (name, versions.VERSIONS[self.win.builds[self.side]].name))
            self.stack.setCurrentWidget(self.aud)
        elif tab == "files":
            self.txt.setLineWrapMode(QPlainTextEdit.NoWrap if out[0] == "hex" else QPlainTextEdit.WidgetWidth)
            self.txt.setPlainText(out[1])
            self.stack.setCurrentWidget(self.txt)
        else:
            self.gl.set_scene(out, name, self.win.linked_camera(self, name, out))
            self.stack.setCurrentWidget(self.gl)
            self.fresh = tab == "maps"
            self.win.update_marks()
            m = out["meta"]
            if tab == "maps":
                t = "%d pieces, %s triangles" % (m["pieces"], format(out["n"] // 3, ","))
                if m.get("extra") is not None:
                    k = sum(c for _, c in m["extra"])
                    t += ". Not in the other build: " + ("%d pieces (%s%s)" % (k, ", ".join(a + (" ×%d" % c if c > 1 else "") for a, c in m["extra"][:6]), ", …" if len(m["extra"]) > 6 else "") if k else "nothing")
                    if not k and self.win.current and self.win.current.status == "c":
                        t += " (only the baked lighting differs)"
                self.info.setText(self.base + "\n" + t)
                self.win.level()


# ---------------------------------------------------------------- main window
class Main(QMainWindow):
    def __init__(self, a, b):
        super().__init__()
        self.resize(1400, 860)
        self.opts = dict(lit=True, wire=False, lods=False, cull=True, diff=True, arrows=True)
        self.link, self.zoom, self.alpha, self.mode = True, 1, False, "both"
        self.tab, self.current, self.over, self.items = "textures", None, {}, {"a": None, "b": None}
        self.status, self.ids = "all", {}
        self.spots, self.spot = [], -1

        top = QHBoxLayout()
        self.head = QLabel()
        self.head.setTextFormat(Qt.RichText)
        self.head.setStyleSheet("font-size:15px")
        top.addWidget(self.head)
        for t, f in (("Choose builds…", self.choose), ("Swap A and B", self.swap)):
            q = QPushButton(t)
            q.clicked.connect(f)
            top.addWidget(q)
        top.addStretch()
        self.modes = QButtonGroup(self)
        for m, t in (("both", "Side by side"), ("a", "A only"), ("b", "B only")):
            q = QPushButton(t, checkable=True)
            q.setProperty("m", m)
            q.setToolTip("Space flips between A and B")
            q.setChecked(m == "both")
            self.modes.addButton(q)
            top.addWidget(q)
        self.modes.buttonClicked.connect(lambda q: self.set_mode(q.property("m")))

        self.tabs = QTabBar(expanding=False)
        for _, t in TABS:
            self.tabs.addTab(t)
        self.tabs.currentChanged.connect(lambda i: self.set_tab(TABS[i][0]))

        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 6, 0)
        self.search = QLineEdit(placeholderText="Filter by name", clearButtonEnabled=True)
        self.search.textChanged.connect(self.filter)
        self.kind = QComboBox()
        self.kind.activated.connect(lambda _: self.set_status(self.kind.currentData()))
        self.model = Rows()
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setShowGrid(False)
        self.table.horizontalHeader().hide()
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(24)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.setColumnWidth(1, 135)
        self.table.selectionModel().currentRowChanged.connect(self.selected)
        for w in (self.search, self.kind, self.table):
            lv.addWidget(w)

        self.panes = {s: Pane(s, self) for s in "ab"}
        pair = QSplitter()
        for s in "ab":
            pair.addWidget(self.panes[s])
        pair.setSizes([500, 500])
        self.tools = QHBoxLayout()
        self.build_tools()
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.addWidget(pair, 1)
        rv.addLayout(self.tools)
        split = QSplitter()
        split.addWidget(left)
        split.addWidget(right)
        split.setSizes([390, 1010])
        split.setStretchFactor(1, 1)
        root = QWidget()
        v = QVBoxLayout(root)
        v.addLayout(top)
        v.addWidget(self.tabs)
        v.addWidget(split, 1)
        self.setCentralWidget(root)

        for s, o in (("a", "b"), ("b", "a")):
            p, q = self.panes[s], self.panes[o]
            p.gl.moved.connect(lambda p=p, q=q: self.sync(p, q))
            p.aud.started.connect(lambda q=q: q.aud.pause())
            for bar in ("horizontalScrollBar", "verticalScrollBar"):
                getattr(p.tex, bar)().valueChanged.connect(getattr(q.tex, bar)().setValue)
        QShortcut(QKeySequence(Qt.Key_Space), self, activated=lambda: self.set_mode({"both": "a", "a": "b", "b": "a"}[self.mode]))
        self.set_builds(a, b)

    # ---- tools row
    def build_tools(self):
        self.tool = {}

        def check(key, text, get, put, tabs):
            c = QCheckBox(text)
            c.setChecked(get())
            if key == "arrows":
                c.setToolTip("Solid red arrow: pieces only in this build. Hollow red arrow: pieces missing here that the other build has. The number is how many pieces it covers.")
            if key == "link":
                c.setToolTip("Maps: drag to look, W A S D to fly, Q/E down/up, Shift faster, wheel to dolly")
            c.toggled.connect(put)
            self.tools.addWidget(c)
            self.tool[c] = tabs

        def opt(k):
            def put(x):
                self.opts[k] = x
                for p in self.panes.values():
                    p.gl.update()
            return lambda: self.opts[k], put
        three = ("models", "maps")
        check("alpha", "Show transparency", lambda: False, self.set_alpha, ("textures",))
        z = QComboBox()
        for n in (1, 2, 4, 8):
            z.addItem("Zoom %d:1" % n, n)
        z.activated.connect(lambda _: self.set_zoom(z.currentData()))
        self.tools.addWidget(z)
        self.tool[z] = ("textures",)
        check("link", "Link cameras", lambda: True, lambda x: setattr(self, "link", x), three)
        for k, t, tb in (("arrows", "Arrows", ("maps",)), ("diff", "Highlight", ("maps",)), ("cull", "Hide wall backs", ("maps",)), ("lit", "Lighting", three),
                         ("wire", "Wireframe", three), ("lods", "All detail levels", ("models",))):
            check(k, t, *opt(k), tb)
        for step, t in ((-1, "◀ Previous"), (1, "Next difference ▶")):
            q = QPushButton(t)
            q.clicked.connect(lambda _=False, step=step: self.jump(step))
            self.tools.addWidget(q)
            self.tool[q] = ("maps",)
        r = QPushButton("Reset view")
        r.clicked.connect(self.reset_view)
        self.tools.addWidget(r)
        self.tool[r] = three
        for t, tb in (("Solid: only here. Hollow: missing here.", ("maps",)),
                      ("Drag: orbit   Right-drag: pan   Wheel: zoom", ("models",)),
                      ("Click the waveform to jump. Starting one side pauses the other.", ("audio",)),
                      ("Compared byte for byte; some level data differs only in leftover padding, so “changed” is a hint here.", ("files",))):
            w = QLabel(t)
            w.setStyleSheet("color:#8d9aa3")
            w.setWordWrap(True)
            w.setMinimumWidth(1)
            self.tools.addWidget(w, 1)
            self.tool[w] = tb
        self.tools.addStretch()

    def level(self):
        """same description height on both sides, so the two views are exactly the same size"""
        ps = list(self.panes.values())
        h = max([54] + [p.info.heightForWidth(max(1, p.info.width())) for p in ps])
        for p in ps:
            p.info.setFixedHeight(h)
            q = p.variant.sizePolicy()
            q.setRetainSizeWhenHidden(any(x.item and len(x.item["r"]) > 1 for x in ps))
            p.variant.setSizePolicy(q)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        QTimer.singleShot(0, self.level)

    def set_alpha(self, x):
        self.alpha = x
        self.redraw_tex()

    def set_zoom(self, z):
        self.zoom = z
        self.redraw_tex()

    def redraw_tex(self):
        for p in self.panes.values():
            p.tex.show_(p.tex.im, self.zoom, self.alpha)

    # ---- builds
    def set_builds(self, a, b):
        self.builds = {"a": a, "b": b}
        for v in [k for k in self.ids if k not in (a, b)]:
            del self.ids[v]
            assets._open.pop(v, None)
        for v in (a, b):
            if v not in self.ids:
                self.ids[v] = compare.load(v)
        ta, tb = (versions.VERSIONS[v][0] for v in (a, b))
        self.setWindowTitle("A51-Explorer: %s vs %s" % (ta, tb))
        ha, hb = html.escape(ta), html.escape(tb)
        self.head.setText("<span style='color:%s'><b>A</b> %s</span> &nbsp;vs&nbsp; <span style='color:%s'><b>B</b> %s</span>&nbsp;&nbsp;" % (COL["a"], ha, COL["b"], hb))
        for s, t in (("a", ta), ("b", tb)):
            self.panes[s].title.setTextFormat(Qt.PlainText)
            self.panes[s].title.setText("%s · %s" % (s.upper(), t))
        self.set_tab(self.tab, keep=self.current.name if self.current else None)

    def choose(self):
        d = Picker(self, self.builds["a"], self.builds["b"])
        if d.exec():
            self.set_builds(*d.choice())
        elif d.renamed:
            self.set_builds(self.builds["a"], self.builds["b"])

    def swap(self):
        self.set_builds(self.builds["b"], self.builds["a"])

    def set_mode(self, m):
        self.mode = m
        for q in self.modes.buttons():
            q.setChecked(q.property("m") == m)
        for s in "ab":
            self.panes[s].setVisible(m in ("both", s))

    # ---- list
    def set_tab(self, tab, keep=None):
        self.tab = tab
        for p in self.panes.values():
            p.aud.clear()
        for w, tabs in self.tool.items():
            w.setVisible(tab in tabs)
        A, B = (self.ids[self.builds[s]][tab] for s in "ab")
        for s, L in (("a", A), ("b", B)):
            self.panes[s].pick.setVisible(tab == "maps")
            self.panes[s].pick.clear()
            if tab == "maps":
                self.panes[s].pick.addItems([i["n"] for i in L])
        self.rows = compare.rows(A, B)
        self.current = None
        self.statusBar().clearMessage()
        self.filter()
        hit = next((i for i, r in enumerate(self.model.rows) if r.name == keep), None) if keep else None
        if hit is None:
            self.show_current()
        else:
            self.table.selectRow(hit)
            self.table.scrollTo(self.model.index(hit, 0))

    def set_status(self, s):
        self.status = s
        self.filter()

    def filter(self, *_):
        words = self.search.text().upper().split()
        hit = [r for r in self.rows if all(w in r.name.upper() for w in words)]
        self.kind.clear()
        for k, t in (("all", "All"), ("a", "Only in A"), ("b", "Only in B"), ("c", "Changed"), ("s", "Identical")):
            self.kind.addItem("%s (%s)" % (t, format(len(hit) if k == "all" else sum(r.status == k for r in hit), ",")), k)
            if k == self.status:
                self.kind.setCurrentIndex(self.kind.count() - 1)
        keep = self.current
        self.table.selectionModel().blockSignals(True)
        self.model.set(hit if self.status == "all" else [r for r in hit if r.status == self.status])
        if keep in self.model.rows:
            self.table.selectRow(self.model.rows.index(keep))
        self.table.selectionModel().blockSignals(False)

    def selected(self, cur, _prev):
        if cur.isValid():
            self.current, self.over = self.model.rows[cur.row()], {}
            self.show_current()

    def override(self, side, name):
        self.over[side] = name
        self.show_current()

    def show_current(self):
        r, notes, empty = self.current, {"a": "", "b": ""}, {}
        for s, o in (("a", "b"), ("b", "a")):
            L = self.ids[self.builds[s]][self.tab]
            it = getattr(r, s) if r else None
            if self.tab == "maps" and s in self.over:
                it = next(i for i in L if i["n"] == self.over[s])
            elif self.tab == "maps" and r and not it:
                m, sc = compare.closest_map(getattr(r, o), L)
                if sc > 0.02:
                    it = m
                    notes[s] = "No map of this name here. Closest match: %d%% of the model names are shared." % round(sc * 100)
            self.items[s] = it
            empty[s] = "Pick something from the list." if not r else "Not under this name. Identical content exists here as\n" + r.twin if r.twin else "Not in this build."
        for s, p in self.panes.items():
            if self.tab == "maps" and self.items[s]:
                p.pick.setCurrentText(self.items[s]["n"])
            elif self.tab == "maps":
                p.pick.setCurrentIndex(-1)
            p.show_item(self.items[s], notes[s], empty[s])

    # ---- difference arrows
    def update_marks(self):
        """each side shows its own extra pieces and, as hollow arrows, the ones only the other side has"""
        self.spots, self.spot = [], -1
        a, b = self.panes["a"], self.panes["b"]
        ok = a.fresh and b.fresh and self.related(a.gl.scene) and self.related(b.gl.scene)
        for p, q in ((a, b), (b, a)):
            p.gl.focus = None
            p.gl.marks = [(c, False) for c in q.gl.scene["marks"]] + [(c, True) for c in p.gl.scene["marks"]] if ok else []
            p.gl.update()
        if ok:
            left = [c for p in (a, b) for c in p.gl.scene["marks"]]
            at = min(left, key=lambda c: c["pos"][0], default=None)
            while left:  # walk to the nearest remaining spot so stepping moves smoothly through the map
                at = min(left, key=lambda c: math.dist(c["pos"], at["pos"]))
                left = [c for c in left if c is not at]
                self.spots.append(at)

    def jump(self, step):
        if not self.spots:
            return self.statusBar().showMessage("No differing pieces to jump to on this map.", 4000)
        self.spot = (self.spot + step) % len(self.spots) if self.spot >= 0 else (0 if step > 0 else len(self.spots) - 1)
        c = self.spots[self.spot]
        for p in self.panes.values():
            p.gl.focus = c
            p.gl.look_at(c["pos"])
            p.gl.update()
        self.statusBar().showMessage("Difference %d of %d" % (self.spot + 1, len(self.spots)))

    # ---- cameras
    @staticmethod
    def related(scene):
        e = scene["meta"].get("extra")
        return e is not None and sum(c for _, c in e) < scene["meta"]["pieces"] * 0.6

    def compatible(self, name, scene, gl):
        return gl.scene is not None and gl.scene["map"] == scene["map"] and (gl.name == name or scene["map"] and self.related(scene) and self.related(gl.scene))

    def linked_camera(self, pane, name, scene):
        q = self.panes["b" if pane.side == "a" else "a"]
        if self.link and q.stack.currentWidget() is q.gl and self.compatible(name, scene, q.gl):
            return q.gl.cam

    def sync(self, p, q):
        if self.link and p.gl.scene and self.compatible(p.gl.name, p.gl.scene, q.gl):
            q.gl.cam = dict(p.gl.cam)
            q.gl.update()

    def reset_view(self):
        for p in self.panes.values():
            if p.gl.scene:
                p.gl.frame()
        if self.panes["a"].stack.currentWidget() is self.panes["a"].gl:
            self.panes["a"].gl.moved.emit()

    def closeEvent(self, e):
        for p in self.panes.values():
            p.token += 1
            p.aud.clear()
        QThreadPool.globalInstance().waitForDone(5000)
        super().closeEvent(e)


def make_app():
    f = QSurfaceFormat()
    f.setDepthBufferSize(24)
    f.setSamples(4)
    f.setVersion(2, 1)
    QSurfaceFormat.setDefaultFormat(f)
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    return app


def main():
    app = make_app()
    d = Picker()
    if not d.exec():
        return
    w = Main(*d.choice())
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    mp.freeze_support()
    main()
