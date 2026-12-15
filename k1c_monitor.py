#!/usr/bin/env python3
"""
Creality K1C Monitor — desktop app for the Creality K1C (2025) on STOCK firmware.
No root access needed: it only talks to Moonraker (HTTP, port 7125) and the camera service.
Монитор Creality K1C (2025) на сток-прошивке. Root не нужен: только Moonraker (порт 7125) и камера.

Install / Установка:  python -m pip install -r requirements.txt
Run / Запуск:         python k1c_app.py
"""
import base64
import math
import re
import statistics
import sys
import time
from datetime import datetime, timedelta
from urllib.parse import quote, urlparse

import requests
from PySide6.QtCore import QPointF, QRectF, QSettings, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import (QBrush, QColor, QDesktopServices, QFont, QFontMetricsF, QGuiApplication, QImage,
                           QLinearGradient, QPainter, QPainterPath, QPalette, QPen, QPixmap, QPolygonF)
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFrame,
                               QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMainWindow,
                               QMessageBox, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSlider,
                               QSpinBox, QStackedWidget, QTabWidget, QVBoxLayout, QWidget)

TIMEOUT = 5
DEFAULT_PORT = 7125
CAM_DEFAULTS = {0: (8000, ""), 1: (8080, "/?action=stream"), 2: (8080, "/?action=stream"), 3: (8000, "")}

# ------------------------------------------------------------------ i18n
LANG = "en"


def _(s, **kw):
    """English text is the key; Russian is looked up in RU (bottom of the file)."""
    t = RU.get(s, s) if LANG == "ru" else s
    return t.format(**kw) if kw else t


# Friendly names. Key = Klipper object name. Edit if a label doesn't match your printer.
NAMES = {
    "extruder": "Nozzle",
    "heater_bed": "Bed",
    "temperature_sensor chamber_temp": "Chamber air",
    "temperature_sensor mcu_temp": "Main board (MCU)",
    "temperature_sensor host_temp": "Host CPU",
    "fan": "Part cooling fan",
    "output_pin fan0": "Part cooling fan",
    "output_pin fan1": "Auxiliary fan (side)",
    "output_pin fan2": "Chamber fan (rear)",
    "heater_fan hotend_fan": "Hotend fan",
    "controller_fan board_fan": "Board fan",
}
MCU_NAMES = {"mcu": "MCU (main)", "mcu nozzle_mcu": "MCU (toolhead)", "mcu leveling_mcu": "MCU (leveling)"}
STATES = {"printing": "Printing", "paused": "Paused", "standby": "Standby",
          "complete": "Complete", "cancelled": "Cancelled", "error": "Error"}

PALETTE = [(-1.0, (99, 102, 241)), (-0.5, (34, 211, 238)), (0.0, (52, 211, 153)),
           (0.5, (251, 191, 36)), (1.0, (244, 63, 94))]   # indigo → cyan → emerald → amber → rose
GRID_COLOR = QColor(120, 120, 135, 70)
AX_X, AX_Y = QColor(249, 115, 22), QColor(139, 92, 246)
GHOST = 0.13
GAP = 0.04


def pretty(name):
    if name in NAMES:
        return _(NAMES[name])
    kind, _x, rest = name.partition(" ")
    return (rest or kind).replace("_", " ").capitalize()


def fmt_dur(sec):
    if sec is None:
        return "—"
    sec = int(max(sec, 0))
    h, rem = divmod(sec, 3600)
    m = rem // 60
    return _("{h} h {m:02d} min", h=h, m=m) if h else _("{m} min", m=m)


def fmt_uptime(sec):
    sec = int(sec)
    d, rem = divmod(sec, 86400)
    h, rem = divmod(rem, 3600)
    return _("{d} d {h} h {m} min", d=d, h=h, m=rem // 60) if d else _("{h} h {m} min", h=h, m=rem // 60)


def fmt_size(n):
    if n is None:
        return "—"
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {_(unit)}" if unit == "B" else f"{n:.1f} {_(unit)}"
        n /= 1024


def lerp(a, b, t):
    t = max(0.0, min(1.0, t))
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def dev_color(ratio, alpha=255):
    ratio = max(-1.0, min(1.0, ratio))
    c = PALETTE[-1][1]
    for (r0, c0), (r1, c1) in zip(PALETTE, PALETTE[1:]):
        if ratio <= r1:
            c = lerp(c0, c1, (ratio - r0) / (r1 - r0))
            break
    return QColor(c[0], c[1], c[2], int(alpha))


def cell_alpha(ratio, lo, hi, hide):
    if lo - 1e-6 <= ratio <= hi + 1e-6:
        return 1.0
    return 0.0 if hide else GHOST


# ------------------------------------------------------------------ theme
def make_palette(dark):
    if dark:
        win, base, text, btn = QColor(30, 31, 38), QColor(23, 24, 30), QColor(230, 232, 240), QColor(48, 50, 62)
    else:
        win, base, text, btn = QColor(243, 244, 248), QColor(255, 255, 255), QColor(28, 30, 38), QColor(233, 235, 241)
    p = QPalette(btn, win)
    R, G = QPalette.ColorRole, QPalette.ColorGroup
    for role, col in ((R.Window, win), (R.WindowText, text), (R.Base, base), (R.AlternateBase, btn),
                      (R.ToolTipBase, base), (R.ToolTipText, text), (R.Text, text), (R.Button, btn),
                      (R.ButtonText, text), (R.Highlight, QColor(99, 102, 241)),
                      (R.HighlightedText, QColor(255, 255, 255)), (R.Link, QColor(99, 102, 241)),
                      (R.PlaceholderText, QColor(140, 143, 155))):
        p.setColor(role, col)
    dis = QColor(140, 143, 155)
    for role in (R.Text, R.ButtonText, R.WindowText):
        p.setColor(G.Disabled, role, dis)
    return p


def system_is_dark(app):
    try:
        return app.styleHints().colorScheme() == Qt.ColorScheme.Dark
    except Exception:
        return False


def apply_theme(app, mode):
    dark = mode == "dark" or (mode == "system" and system_is_dark(app))
    app.setPalette(make_palette(dark))


# ------------------------------------------------------------------ Moonraker
class Moonraker:
    def __init__(self, host, port):
        self.base = f"http://{host}:{port}"
        self.s = requests.Session()

    def get(self, path, **kw):
        r = self.s.get(self.base + path, timeout=TIMEOUT, **kw)
        r.raise_for_status()
        return r

    def result(self, path):
        return self.get(path).json()["result"]

    def objects_list(self):
        return self.result("/printer/objects/list")["objects"]

    def query(self, names):
        q = "&".join(quote(n, safe="") for n in names)
        return self.result("/printer/objects/query?" + q)["status"]


def api_post(base, path, payload=None, timeout=15):
    """POST to Moonraker. Returns (ok, error_message)."""
    try:
        r = requests.post(base + path, json=payload, timeout=timeout)
        if r.status_code >= 400:
            msg = None
            try:
                msg = r.json().get("error", {}).get("message")
            except Exception:
                pass
            return False, msg or f"HTTP {r.status_code}: {r.text[:200]}"
        return True, ""
    except requests.RequestException as e:
        return False, str(e)


def friendly_error(msg):
    low = (msg or "").lower()
    rules = [("must home", "Axes are not homed. Home the printer first."),
             ("not ready", "Klipper is not ready."),
             ("shutdown", "Klipper is in a shutdown state. Restart the firmware on the printer."),
             ("disconnected", "Klipper is disconnected from Moonraker."),
             ("print in progress", "The printer is busy printing."),
             ("already", "The printer is already doing this."),
             ("no active print", "There is no active print."),
             ("out of range", "Requested move is out of range."),
             ("timed out", "The printer did not answer in time."),
             ("connection", "Cannot reach the printer.")]
    for key, text in rules:
        if key in low:
            return _(text) + "\n\n" + msg
    return msg or _("Unknown error")


def thumb_from_gcode(mr, fname):
    buf = b""
    try:
        with mr.s.get(mr.base + "/server/files/gcodes/" + quote(fname),
                      headers={"Range": "bytes=0-2000000"}, stream=True, timeout=TIMEOUT) as r:
            r.raise_for_status()
            for chunk in r.iter_content(65536):
                buf += chunk
                if len(buf) > 2_000_000:
                    break
    except requests.RequestException:
        return None
    pat = re.compile(r";\s*(?:thumbnail\w*|png|jpg|jpeg)\s+begin\s+(\d+)\s*[x*]\s*(\d+)\s+\d+\s*\n(.*?)"
                     r";\s*(?:thumbnail\w*|png|jpg|jpeg)\s+end", re.S | re.I)
    best = None
    for m in pat.finditer(buf.decode("utf-8", "ignore")):
        size = int(m.group(1)) * int(m.group(2))
        if best is None or size > best[0]:
            best = (size, m.group(3))
    if not best:
        return None
    b64 = "".join(re.sub(r"^;\s?", "", ln) for ln in best[1].splitlines()).strip()
    try:
        return base64.b64decode(b64)
    except Exception:
        return None


def fetch_thumb(mr, fname, meta):
    thumbs = meta.get("thumbnails") or []
    if thumbs:
        best = max(thumbs, key=lambda t: t.get("width", 0) * t.get("height", 0))
        d = fname.rsplit("/", 1)[0] + "/" if "/" in fname else ""
        try:
            return mr.get("/server/files/gcodes/" + quote(d + best["relative_path"])).content
        except requests.RequestException:
            pass
    return thumb_from_gcode(mr, fname)


def parse_cfg_points(text):
    return [[float(x) for x in ln.split(",") if x.strip()]
            for ln in str(text).strip().splitlines() if ln.strip()]


# ------------------------------------------------------------------ background workers
class Poller(QThread):
    data = Signal(dict)
    failed = Signal(str)

    def __init__(self, host, port, interval=2.0):
        super().__init__()
        self.mr = Moonraker(host, port)
        self.interval = interval
        self._stop = False
        self._refresh = False
        self.meta = {}
        self.thumb_file = None
        self.cfg_try = 0.0
        self.info_ts = 0.0
        self.storage_ts = 0.0
        self.cfg_settings = None

    def stop(self):
        self._stop = True

    def refresh(self):
        self._refresh = True

    def refresh_texts(self):
        self.info_ts = 0.0
        self.thumb_file = None

    def run(self):
        try:
            objs = self.mr.objects_list()
        except Exception as e:
            self.failed.emit(_("Connection failed: {e}", e=e))
            return
        self.objs = set(objs)
        self.temps = [o for o in objs if re.fullmatch(r"extruder\d*", o) or o == "heater_bed"
                      or o.split()[0] in ("heater_generic", "temperature_sensor", "temperature_fan")]
        self.fans = [o for o in objs if o.split()[0] in
                     ("fan", "heater_fan", "controller_fan", "fan_generic", "temperature_fan")
                     or (o.startswith("output_pin") and "fan" in o.lower())]
        self.mcus = sorted(o for o in objs if o == "mcu" or o.startswith("mcu "))
        while not self._stop:
            try:
                d = self.collect()
                if time.time() - self.info_ts > 30:
                    d["info"] = self.collect_info()
                    self.info_ts = time.time()
                if time.time() - self.storage_ts > 60:
                    d["storage"] = self.collect_storage()
                    self.storage_ts = time.time()
                self.data.emit(d)
            except Exception as e:
                self.failed.emit(_("Connection error: {e}", e=e))
            for _i in range(int(self.interval * 10)):
                if self._stop:
                    return
                if self._refresh:
                    self._refresh = False
                    self.cfg_try = 0.0
                    break
                self.msleep(100)

    def collect(self):
        base = ["print_stats", "virtual_sdcard", "display_status", "bed_mesh", "toolhead", "gcode_move", "webhooks"]
        want = [o for o in dict.fromkeys(base + self.temps + self.fans) if o in self.objs]
        st = self.mr.query(want)
        ps, vs, ds = st.get("print_stats", {}), st.get("virtual_sdcard", {}), st.get("display_status", {})
        fname = ps.get("filename") or ""
        if "gcodes/" in fname:
            fname = fname.split("gcodes/", 1)[1]
        prog = vs.get("progress") or ds.get("progress") or 0.0
        elapsed = ps.get("print_duration") or 0
        meta = self.get_meta(fname) if fname else {}
        est = meta.get("estimated_time")
        remaining = None
        if fname and prog >= 0.03:
            remaining = elapsed / prog - elapsed
        elif est:
            remaining = est - elapsed
        info = ps.get("info") or {}
        gm, th, wh = st.get("gcode_move", {}), st.get("toolhead", {}), st.get("webhooks", {})
        raw = ps.get("state")
        out = {
            "state": _(STATES[raw]) if raw in STATES else (raw or "?").capitalize(),
            "raw_state": raw, "print_msg": ps.get("message") or "",
            "klippy": wh.get("state"), "klippy_msg": wh.get("state_message") or "",
            "homed": th.get("homed_axes") or "",
            "filename": fname, "progress": prog, "elapsed": elapsed, "remaining": remaining,
            "layer": info.get("current_layer"), "total_layer": info.get("total_layer"),
            "z": (th.get("position") or [0, 0, 0])[2],
            "object_height": meta.get("object_height"),
            "filament": ps.get("filament_used"),
            "speed": gm.get("speed_factor"), "flow": gm.get("extrude_factor"),
            "slicer": ((meta.get("slicer") or "") + " " + (meta.get("slicer_version") or "")).strip(),
            "temps": [], "fans": [],
        }
        for n in self.temps:
            d = st.get(n, {})
            if "temperature" in d:
                out["temps"].append((pretty(n), n, d["temperature"], d.get("target"), d.get("power")))
        seen = set()
        for n in self.fans:
            d = st.get(n, {})
            v = d.get("speed", d.get("value"))
            if v is None:
                continue
            label = pretty(n)
            if label in seen:
                label = f"{label} [{n.split()[-1]}]"
            seen.add(label)
            out["fans"].append((label, n, v, d.get("rpm")))
        if fname != self.thumb_file:
            self.thumb_file = fname
            out["thumb"] = (fetch_thumb(self.mr, fname, meta) if fname else None) or b""
        out["mesh"] = self.collect_mesh(st)
        return out

    def get_meta(self, fname):
        if fname not in self.meta:
            try:
                self.meta[fname] = self.mr.result("/server/files/metadata?filename=" + quote(fname))
            except requests.RequestException:
                self.meta[fname] = {}
        return self.meta[fname]

    def collect_mesh(self, st):
        bm = st.get("bed_mesh") or {}
        src = {}
        cur = bm.get("probed_matrix") or []
        if cur and cur[0]:
            name = bm.get("profile_name") or ""
            src[f"loaded:{name}"] = dict(kind="loaded", name=name, matrix=cur, mn=bm.get("mesh_min"), mx=bm.get("mesh_max"))
        for name, p in (bm.get("profiles") or {}).items():
            pts, mp = p.get("points"), p.get("mesh_params") or {}
            if pts:
                has = all(k in mp for k in ("min_x", "max_x", "min_y", "max_y"))
                src[f"saved:{name}"] = dict(kind="saved", name=name, matrix=pts,
                                            mn=[mp["min_x"], mp["min_y"]] if has else None,
                                            mx=[mp["max_x"], mp["max_y"]] if has else None)
        if not src and time.time() - self.cfg_try > 30 and "configfile" in self.objs:
            self.cfg_try = time.time()
            try:
                cfg = self.mr.query(["configfile"]).get("configfile", {}).get("config", {})
                for key, val in cfg.items():
                    if key.startswith("bed_mesh ") and "points" in val:
                        try:
                            mn = [float(val["min_x"]), float(val["min_y"])]
                            mx = [float(val["max_x"]), float(val["max_y"])]
                        except (KeyError, ValueError):
                            mn = mx = None
                        name = key.split(" ", 1)[1]
                        src[f"config:{name}"] = dict(kind="config", name=name,
                                                     matrix=parse_cfg_points(val["points"]), mn=mn, mx=mx)
            except Exception:
                pass
        return src

    def collect_storage(self):
        out = {"total": None, "used": None, "free": None,
               "gcode": [0, 0], "timelapse": [0, 0], "other": [0, 0], "has_tl_root": False}
        try:
            du = self.mr.result("/server/files/directory?path=gcodes&extended=false").get("disk_usage") or {}
            out.update(total=du.get("total"), used=du.get("used"), free=du.get("free"))
        except Exception:
            pass
        try:
            roots = [r["name"] for r in self.mr.result("/server/files/roots")]
        except Exception:
            roots = ["gcodes"]
        out["has_tl_root"] = "timelapse" in roots
        for name in roots:
            if name in ("config_examples", "docs"):
                continue
            try:
                files = self.mr.result("/server/files/list?root=" + quote(name))
            except Exception:
                continue
            for f in files:
                size = f.get("size") or 0
                path = (f.get("path") or "").lower()
                if name == "timelapse" or (name == "gcodes" and path.startswith("timelapse")):
                    key = "timelapse"
                elif name == "gcodes":
                    key = "gcode"
                else:
                    key = "other"
                out[key][0] += size
                out[key][1] += 1
        return out

    def collect_info(self):
        def safe(path, *keys):
            try:
                r = self.mr.result(path)
                for k in keys:
                    r = r[k]
                return r
            except Exception:
                return {}

        pi = safe("/printer/info")
        si = safe("/server/info")
        sy = safe("/machine/system_info", "system_info")
        pr = safe("/machine/proc_stats")
        hist = safe("/server/history/totals", "job_totals")
        if self.cfg_settings is None:
            try:
                self.cfg_settings = self.mr.query(["configfile"])["configfile"].get("settings", {})
            except Exception:
                self.cfg_settings = {}
        cfg = self.cfg_settings
        pcfg = cfg.get("printer", {})
        prod = sy.get("product_info") or {}

        def lim(ax, dmin, dmax):
            c = cfg.get("stepper_" + ax, {})
            try:
                return (float(c.get("position_min", dmin)), float(c.get("position_max", dmax)))
            except (TypeError, ValueError):
                return (dmin, dmax)

        limits = {"x": lim("x", 0, 220), "y": lim("y", 0, 220), "z": lim("z", 0, 250)}
        has_lim = all(("stepper_" + a) in cfg for a in "xyz")
        vol = " × ".join(f"{limits[a][1]:.0f}" for a in "xyz") + " " + _("mm") if has_lim else None
        noz = cfg.get("extruder", {}).get("nozzle_diameter")
        spd = None
        if pcfg.get("max_velocity"):
            spd = f"{float(pcfg['max_velocity']):.0f} {_('mm/s')} / {float(pcfg.get('max_accel', 0)):.0f} {_('mm/s²')}"
        hst = None
        if hist and hist.get("total_jobs") is not None:
            hst = _("{n} jobs · {h:.0f} h · {m:.0f} m", n=hist["total_jobs"], h=hist.get("total_print_time", 0) / 3600,
                    m=hist.get("total_filament_used", 0) / 1000)
        kst = (pi.get("state") or "").capitalize()
        device = [
            (_("Name"), pi.get("hostname")),
            (_("Manufacturer"), prod.get("manufacturer") or prod.get("vendor") or "Creality"),
            (_("Model"), prod.get("machine_type") or prod.get("device_name") or "K1C"),
            (_("Klipper state"), _(kst) if kst else None),
            (_("Kinematics"), pcfg.get("kinematics")),
            (_("Build volume"), vol),
            (_("Nozzle"), f"{noz} {_('mm')}" if noz else None),
            (_("Max speed / accel"), spd),
            (_("Print history"), hst),
        ]
        ci, dist = sy.get("cpu_info") or {}, sy.get("distribution") or {}
        cpu = ci.get("cpu_desc") or ci.get("hardware_desc") or ci.get("processor") or ci.get("model")
        if cpu and ci.get("cpu_count"):
            cpu += f" ×{ci['cpu_count']}"
        mem = pr.get("system_memory") or {}
        ram = f"{mem.get('used', 0) / 1024:.0f} / {mem['total'] / 1024:.0f} {_('MB')}" if mem.get("total") else None
        system = [
            ("Klipper", pi.get("software_version")),
            ("Moonraker", si.get("moonraker_version")),
            (_("OS"), " ".join(x for x in (dist.get("name"), dist.get("version")) if x) or None),
            (_("CPU"), cpu),
            (_("RAM used"), ram),
            (_("Uptime"), fmt_uptime(pr["system_uptime"]) if pr.get("system_uptime") else None),
        ]
        if self.mcus:
            try:
                mc = self.mr.query(self.mcus)
            except Exception:
                mc = {}
            for n in self.mcus:
                d = mc.get(n, {})
                chip = (d.get("mcu_constants") or {}).get("MCU")
                ver = (d.get("mcu_version") or "")[:28]
                label = _(MCU_NAMES[n]) if n in MCU_NAMES else "MCU (" + n.split()[-1] + ")"
                system.append((label, " · ".join(x for x in (chip, ver) if x) or None))
        fix = lambda rows: [(k, v if v else "—") for k, v in rows]
        return {"device": fix(device), "system": fix(system), "limits": limits}


class Action(QThread):
    done = Signal(bool, str)

    def __init__(self, base, path, payload=None):
        super().__init__()
        self.base, self.path, self.payload = base, path, payload

    def run(self):
        self.done.emit(*api_post(self.base, self.path, self.payload))


class ScriptRunner(QThread):
    """Runs G-code scripts one step at a time. Steps: (label, script, final)."""
    progress = Signal(int, int, str)
    done = Signal(bool, str)

    def __init__(self, base, steps):
        super().__init__()
        self.base, self.steps = base, steps
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        total = len(self.steps)
        for i, (label, script, final) in enumerate(self.steps):
            if self._stop and not final:
                continue
            self.progress.emit(i, total, label)
            ok, msg = api_post(self.base, "/printer/gcode/script", {"script": script}, timeout=900)
            if not ok:
                self.done.emit(False, msg)
                return
        self.done.emit(True, "stopped" if self._stop else "")


# ------------------------------------------------------------------ camera
class CameraWorker(QThread):
    frame = Signal(bytes)
    info = Signal(str)

    def __init__(self, url, mode):
        super().__init__()
        self.url, self.mode = url, mode
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        self.run_snapshot() if self.mode == "snapshot" else self.run_stream()

    def run_snapshot(self):
        s = requests.Session()
        while not self._stop:
            t = time.time()
            try:
                r = s.get(self.url, timeout=5)
                r.raise_for_status()
                self.frame.emit(r.content)
            except Exception as e:
                self.info.emit(_("Error: {e}", e=e))
            while time.time() - t < 1.0 and not self._stop:
                self.msleep(50)

    def run_stream(self):
        while not self._stop:
            try:
                with requests.get(self.url, stream=True, timeout=(4, 8)) as r:
                    r.raise_for_status()
                    buf, last = b"", 0.0
                    for chunk in r.iter_content(8192):
                        if self._stop:
                            return
                        buf += chunk
                        while True:
                            a = buf.find(b"\xff\xd8")
                            if a < 0:
                                buf = buf[-1:]
                                break
                            b = buf.find(b"\xff\xd9", a + 2)
                            if b < 0:
                                buf = buf[a:]
                                if len(buf) > 3_000_000:
                                    buf = b""
                                break
                            jpg, buf = buf[a:b + 2], buf[b + 2:]
                            now = time.time()
                            if now - last >= 0.05:
                                last = now
                                self.frame.emit(jpg)
            except Exception as e:
                self.info.emit(_("Stream error: {e} — retrying…", e=e))
                for _i in range(20):
                    if self._stop:
                        return
                    self.msleep(100)


class CameraProbe(QThread):
    done = Signal(object)   # (mode, port, path) or None

    def __init__(self, host, mr_port):
        super().__init__()
        self.host, self.mr_port = host, mr_port

    def run(self):
        cands = []
        try:
            ws = requests.get(f"http://{self.host}:{self.mr_port}/server/webcams/list", timeout=3).json()["result"]["webcams"]
            for w in ws:
                for key in ("snapshot_url", "stream_url"):
                    u = w.get(key)
                    if not u:
                        continue
                    cands += [u] if u.startswith("http") else [f"http://{self.host}:{p}{u}" for p in (80, 4408, 4409, 8080)]
        except Exception:
            pass
        for port, path in ((8080, "/?action=snapshot"), (4408, "/webcam/?action=snapshot"),
                           (4409, "/webcam/?action=snapshot"), (80, "/webcam/?action=snapshot"),
                           (8081, "/?action=snapshot")):
            cands.append(f"http://{self.host}:{port}{path}")
        for url in cands:
            try:
                with requests.get(url, timeout=2.5, stream=True) as r:
                    ct = r.headers.get("Content-Type", "")
                    if r.ok and ("image" in ct or "multipart" in ct):
                        u = urlparse(url)
                        path = u.path + ("?" + u.query if u.query else "")
                        self.done.emit((1, u.port or 80, path.replace("snapshot", "stream")))
                        return
            except Exception:
                continue
        # WebRTC player page (the K1C serves it on port 8000)
        for port in (8000, 8080):
            try:
                with requests.get(f"http://{self.host}:{port}/", timeout=2.5, stream=True) as r:
                    if r.ok and "html" in r.headers.get("Content-Type", ""):
                        self.done.emit((3 if sys.platform == "darwin" else 0, port, ""))
                        return
            except Exception:
                continue
        self.done.emit(None)


def align_answer(offer_sdp, answer_sdp):
    """Printers answer H.264 with their own parameters, attribute order and payload numbers; aiortc is strict about all three.
    Re-label every H.264 payload type of the answer with the parameters we offered. Returns (sdp, [h264 payload types])."""
    lines = answer_sdp.splitlines()
    names = lambda ls: {m.group(1): m.group(2).lower() for ln in ls if (m := re.match(r"a=rtpmap:(\d+) ([^/\s]+)", ln))}
    on, an = names(offer_sdp.splitlines()), names(lines)
    of = {m.group(1): m.group(2) for ln in offer_sdp.splitlines()
          if (m := re.match(r"a=fmtp:(\d+) (.*)", ln)) and on.get(m.group(1)) == "h264"}
    fm = list(of.values())[-1]                          # used for payload numbers we never offered
    mv = re.search(r"^m=video \S+ \S+ (.*)$", answer_sdp, re.M)
    fmtp_pts = {m.group(1) for ln in lines if (m := re.match(r"a=fmtp:(\d+) .*profile-level-id", ln))}
    h264 = [pt for pt in (mv.group(1).split() if mv else []) if an.get(pt) == "h264" or (pt not in an and pt in fmtp_pts)]
    out = []
    for ln in lines:
        m = re.match(r"a=(rtpmap|fmtp):(\d+) ", ln)
        if m and m.group(2) in h264:
            if m.group(1) == "rtpmap":
                out += [ln, f"a=fmtp:{m.group(2)} {of.get(m.group(2), fm)}"]
            continue
        out.append(ln)
        if ln.startswith("m=video"):                     # H.264 payload types the printer never described
            for pt in h264:
                if pt not in an:
                    out += [f"a=rtpmap:{pt} H264/90000", f"a=fmtp:{pt} {of.get(pt, fm)}"]
    return "\r\n".join(out) + "\r\n", [int(p) for p in h264]


async def accept_pts(pc, pts):
    """aiortc receives only under the payload numbers of our own offer; also accept the ones the printer really uses."""
    import asyncio
    rx = pc.getReceivers()[0]
    for _i in range(100):                                # the receiver gets its codec table once the DTLS link is up
        if rx._RTCRtpReceiver__codecs:
            break
        await asyncio.sleep(0.1)
    codecs = rx._RTCRtpReceiver__codecs
    base = next((c for c in codecs.values() if c.mimeType.lower() == "video/h264"), None)
    for pt in pts if base else []:
        codecs.setdefault(pt, base)
        rx.transport._rtp_router.payload_type_table.setdefault(pt, set()).add(rx)


def save_debug(offer, answer):
    import os
    path = os.path.expanduser("~/k1c_webrtc_debug.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write("OFFER\n" + offer + "\nANSWER\n" + answer)
    return path


async def no_video(pc, answer):
    n = b = 0
    for st in (await pc.getStats()).values():
        if st.type == "inbound-rtp":
            n, b = getattr(st, "packetsReceived", 0), getattr(st, "bytesReceived", 0)
    return (_("No video frames for 10 s (ICE: {ice}, link: {link}, RTP packets: {n}, bytes: {b})",
              ice=pc.iceConnectionState, link=pc.connectionState, n=n, b=b) + "\n" + save_debug(pc.localDescription.sdp, answer))


class WebRTCWorker(QThread):
    """Receives the K1C camera over WebRTC. Signalling = the printer's own page: POST base64(json offer) -> base64(json answer)."""
    image = Signal(QImage)
    info = Signal(str)

    def __init__(self, url):
        super().__init__()
        self.url = url
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        try:
            import asyncio
            import aiortc  # noqa: F401
        except ImportError:
            self.info.emit(_("WebRTC needs the 'aiortc' package: python -m pip install aiortc numpy"))
            return
        while not self._stop:
            try:
                asyncio.run(self.session())
            except Exception as e:
                self.info.emit(_("Stream error: {e} — retrying…", e=e))
            for _i in range(30):
                if self._stop:
                    return
                self.msleep(100)

    async def session(self):
        import asyncio
        import json
        from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription
        pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))   # LAN only: no STUN needed
        pc.addTransceiver("video", direction="sendrecv")
        try:
            await pc.setLocalDescription(await pc.createOffer())
            body = base64.b64encode(json.dumps({"type": "offer", "sdp": pc.localDescription.sdp}).encode())
            r = await asyncio.get_running_loop().run_in_executor(
                None, lambda: requests.post(self.url, data=body, headers={"Content-Type": "plain/text"}, timeout=8))
            r.raise_for_status()
            ans = json.loads(base64.b64decode(r.text))
            try:
                sdp, pts = align_answer(pc.localDescription.sdp, ans["sdp"])
                await pc.setRemoteDescription(RTCSessionDescription(sdp=sdp, type=ans["type"]))
                await accept_pts(pc, pts)
            except Exception:                    # tell the user what the printer sent, and keep the details in a file
                info = " | ".join(re.findall(r"^(?:m=video[^\r\n]*|a=(?:rtpmap|fmtp):[^\r\n]*)", ans["sdp"], re.M))
                raise RuntimeError(_("The printer's answer has a video codec this app cannot decode: {c}", c=info[:500])
                                   + "\n" + save_debug(pc.localDescription.sdp, ans["sdp"]))
            rx = pc.getReceivers()[0]
            track, last, got = rx.track, 0.0, asyncio.Event()
            ssrcs = {int(x) for x in re.findall(r"a=ssrc:(\d+)", ans["sdp"])}

            async def key_frames():              # a browser asks for a key frame when it joins; so do we, until the picture appears
                while not got.is_set():
                    for ssrc in ssrcs | set(rx._RTCRtpReceiver__remote_streams):
                        await rx._send_rtcp_pli(ssrc)
                    await asyncio.sleep(1.5)
            task = asyncio.ensure_future(key_frames())
            try:
                while not self._stop:
                    try:
                        frame = await asyncio.wait_for(track.recv(), 10)
                    except asyncio.TimeoutError:
                        raise RuntimeError(await no_video(pc, ans["sdp"]))
                    got.set()
                    if time.time() - last < 0.06:        # ~15 fps is plenty for a monitor
                        continue
                    last = time.time()
                    arr = frame.to_ndarray(format="rgb24")
                    h, w = arr.shape[:2]
                    self.image.emit(QImage(arr.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy())
            finally:
                task.cancel()
        finally:
            await pc.close()


class VideoLabel(QLabel):
    def __init__(self):
        super().__init__(_("Press Start to view the camera"))
        self.pm = None
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.setMinimumSize(320, 200)
        self.setWordWrap(True)
        self.setStyleSheet("background: #14151a; color: #8b8fa3; border-radius: 10px;")

    def set_frame(self, pm):
        self.pm = pm
        self.fit()

    def show_message(self, text):
        self.pm = None
        self.setPixmap(QPixmap())
        self.setText(text)

    def fit(self):
        if self.pm:
            self.setPixmap(self.pm.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                          Qt.TransformationMode.SmoothTransformation))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.fit()


# ------------------------------------------------------------------ mesh stats
def axis(n, lo, hi):
    if lo is None or hi is None or n < 2:
        return [float(i) for i in range(n)]
    return [lo + (hi - lo) * i / (n - 1) for i in range(n)]


def mesh_stats(matrix, mn, mx):
    rows, cols = len(matrix), len(matrix[0])
    xs = axis(cols, mn[0] if mn else None, mx[0] if mx else None)
    ys = axis(rows, mn[1] if mn else None, mx[1] if mx else None)
    pts = [(matrix[r][c], r, c) for r in range(rows) for c in range(cols)]
    vals = [p[0] for p in pts]
    mean = statistics.fmean(vals)
    hi, lo = max(pts), min(pts)
    rng = hi[0] - lo[0]
    tilt_x = statistics.fmean(matrix[r][-1] for r in range(rows)) - statistics.fmean(matrix[r][0] for r in range(rows))
    tilt_y = statistics.fmean(matrix[-1]) - statistics.fmean(matrix[0])
    if rng <= 0.10:
        grade, color = "Excellent", "#2e9e4f"
    elif rng <= 0.20:
        grade, color = "Good", "#7aa62e"
    elif rng <= 0.30:
        grade, color = "Noticeable tilt", "#d9941a"
    else:
        grade, color = "Strong tilt", "#d6453b"
    return dict(rows=rows, cols=cols, xs=xs, ys=ys, mean=mean, rng=rng, sd=statistics.pstdev(vals),
                hi=hi, lo=lo, tilt_x=tilt_x, tilt_y=tilt_y, grade=grade, color=color, has_xy=mn is not None,
                scale=max(max(abs(v - mean) for v in vals), 0.05))


def text_color_for(col):
    lum = 0.299 * col.red() + 0.587 * col.green() + 0.114 * col.blue()
    return QColor(24, 24, 32) if lum > 140 else QColor(255, 255, 255)


# ------------------------------------------------------------------ 2D map
class MeshWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.matrix = None
        self.mn = self.mx = None
        self.smooth = False
        self.lo, self.hi, self.hide = -1.0, 1.0, False
        self.setMinimumSize(400, 360)

    def set_data(self, matrix, mn, mx):
        self.matrix, self.mn, self.mx = matrix, mn, mx
        self.update()

    def set_filter(self, lo, hi, hide):
        self.lo, self.hi, self.hide = lo, hi, hide
        self.update()

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pal = self.palette()
        p.fillRect(self.rect(), pal.color(QPalette.ColorRole.Window))
        fg = pal.color(QPalette.ColorRole.WindowText)
        p.setPen(fg)
        if not self.matrix:
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, _("No bed mesh data"))
            return
        m = self.matrix
        s = mesh_stats(m, self.mn, self.mx)
        rows, cols, mean, scale = s["rows"], s["cols"], s["mean"], s["scale"]
        ratio = lambda r, c: (m[r][c] - mean) / scale
        alpha = lambda r, c: cell_alpha(ratio(r, c), self.lo, self.hi, self.hide)

        left, top, right, bottom = 64, 36, 24, 74
        W, H = self.width() - left - right, self.height() - top - bottom
        cell = max(8.0, min(W / cols, H / rows))
        gw, gh = cell * cols, cell * rows
        x0, y0 = left + (W - gw) / 2, top + (H - gh) / 2

        def cell_rect(r, c):
            return QRectF(x0 + c * cell, y0 + (rows - 1 - r) * cell, cell, cell)

        if self.smooth:
            img = QImage(cols, rows, QImage.Format.Format_ARGB32)
            for r in range(rows):
                for c in range(cols):
                    img.setPixelColor(c, rows - 1 - r, dev_color(ratio(r, c), 255 * alpha(r, c)))
            p.drawImage(QPointF(x0, y0), img.scaled(int(gw), int(gh), Qt.AspectRatioMode.IgnoreAspectRatio,
                                                    Qt.TransformationMode.SmoothTransformation))
        else:
            for r in range(rows):
                for c in range(cols):
                    a = alpha(r, c)
                    if a > 0:
                        p.fillRect(cell_rect(r, c), dev_color(ratio(r, c), 255 * a))

        p.setPen(QPen(GRID_COLOR, 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        for r in range(rows):
            for c in range(cols):
                p.drawRect(cell_rect(r, c))

        f = QFont(self.font())
        f.setPointSizeF(max(7.0, min(16.0, cell / 5.0)))
        p.setFont(f)
        for r in range(rows):
            for c in range(cols):
                a = alpha(r, c)
                if a >= 1.0:
                    p.setPen(text_color_for(dev_color(ratio(r, c))))
                elif a > 0:
                    dim = QColor(fg)
                    dim.setAlpha(70)
                    p.setPen(dim)
                else:
                    continue
                p.drawText(cell_rect(r, c), Qt.AlignmentFlag.AlignCenter, f"{m[r][c] - mean:+.2f}")

        for (v, r, c), mark in ((s["hi"], "▲"), (s["lo"], "▼")):
            if alpha(r, c) < 1.0:
                continue
            rect = cell_rect(r, c)
            p.setPen(QPen(QColor(24, 24, 32, 210), 2.5))
            p.drawRect(rect.adjusted(1.5, 1.5, -1.5, -1.5))
            p.setPen(QColor(24, 24, 32))
            p.drawText(rect.adjusted(5, 2, 0, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, mark)

        p.setPen(QPen(GRID_COLOR.darker(130), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(QRectF(x0, y0, gw, gh))

        # ---- axes: every caption sits on its own row, so nothing overlaps
        lf = QFont(self.font())
        lf.setPointSizeF(10)
        p.setFont(lf)
        p.setPen(fg)
        for c in range(cols):
            p.drawText(QRectF(x0 + c * cell, y0 + gh + 3, cell, 16), Qt.AlignmentFlag.AlignCenter,
                       f"{s['xs'][c]:.0f}" if s["has_xy"] else str(c + 1))
        for r in range(rows):
            p.drawText(QRectF(x0 - 48, y0 + (rows - 1 - r) * cell, 42, cell),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       f"{s['ys'][r]:.0f}" if s["has_xy"] else str(r + 1))
        bf = QFont(lf)
        bf.setBold(True)
        gray_c = QColor(fg)
        gray_c.setAlpha(150)
        p.setFont(bf)
        p.setPen(AX_X)
        p.drawText(QRectF(x0, y0 + gh + 21, gw, 16), Qt.AlignmentFlag.AlignCenter, _("X, mm  →"))
        p.setPen(AX_Y)
        p.drawText(QRectF(x0 - 62, y0 - 28, 120, 16), Qt.AlignmentFlag.AlignLeft, _("Y, mm  ↑"))
        p.setFont(lf)
        p.setPen(gray_c)
        row3 = QRectF(x0, y0 + gh + 40, gw, 16)
        p.drawText(row3, Qt.AlignmentFlag.AlignLeft, "◀  " + _("LEFT"))
        p.drawText(row3, Qt.AlignmentFlag.AlignRight, _("RIGHT") + "  ▶")
        p.drawText(row3, Qt.AlignmentFlag.AlignCenter, _("FRONT of printer"))
        p.drawText(QRectF(x0, y0 - 28, gw, 16), Qt.AlignmentFlag.AlignCenter, _("BACK"))


# ------------------------------------------------------------------ range scale
class RangeScale(QWidget):
    changed = Signal(float, float)

    def __init__(self):
        super().__init__()
        self.lo, self.hi, self.scale = -1.0, 1.0, 0.05
        self._drag = None
        self.setFixedWidth(108)
        self.setMinimumHeight(260)
        self.setMouseTracking(True)

    def bar(self):
        return QRectF(14, 30, 18, max(10, self.height() - 30 - 54))

    def y_of(self, ratio):
        b = self.bar()
        return b.top() + (1 - ratio) / 2 * b.height()

    def r_of(self, y):
        b = self.bar()
        return max(-1.0, min(1.0, 1 - 2 * (y - b.top()) / b.height()))

    def set_scale(self, s):
        self.scale = s
        self.update()

    def set_range(self, lo, hi):
        self.lo, self.hi = lo, hi
        self.update()
        self.changed.emit(lo, hi)

    def reset(self):
        self.set_range(-1.0, 1.0)

    def pick(self, y):
        dl, dh = abs(y - self.y_of(self.lo)), abs(y - self.y_of(self.hi))
        if min(dl, dh) > 16:
            return None
        return "hi" if dh < dl else "lo"

    def mousePressEvent(self, e):
        self._drag = self.pick(e.position().y())

    def mouseMoveEvent(self, e):
        y = e.position().y()
        if not self._drag:
            self.setCursor(Qt.CursorShape.SizeVerCursor if self.pick(y) else Qt.CursorShape.ArrowCursor)
            return
        r = self.r_of(y)
        r = 1.0 if r > 0.97 else (-1.0 if r < -0.97 else r)
        if self._drag == "hi":
            self.hi = max(r, self.lo + GAP)
        else:
            self.lo = min(r, self.hi - GAP)
        self.update()
        self.changed.emit(self.lo, self.hi)

    def mouseReleaseEvent(self, e):
        self._drag = None

    def mouseDoubleClickEvent(self, e):
        self.reset()

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pal = self.palette()
        win, fg = pal.color(QPalette.ColorRole.Window), pal.color(QPalette.ColorRole.WindowText)
        p.fillRect(self.rect(), win)
        b = self.bar()
        grad = QLinearGradient(0, b.top(), 0, b.bottom())
        for ratio, _c in PALETTE:
            grad.setColorAt((1 - ratio) / 2, dev_color(ratio))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(grad))
        p.drawRoundedRect(b, 4, 4)
        veil = QColor(win)
        veil.setAlpha(190)
        yh, yl = self.y_of(self.hi), self.y_of(self.lo)
        p.setBrush(veil)
        p.drawRect(QRectF(b.left(), b.top(), b.width(), max(0, yh - b.top())))
        p.drawRect(QRectF(b.left(), yl, b.width(), max(0, b.bottom() - yl)))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(GRID_COLOR.darker(130), 1))
        p.drawRoundedRect(b, 4, 4)

        f = QFont(self.font())
        f.setPointSizeF(9)
        p.setFont(f)
        p.setPen(fg)
        p.drawText(QRectF(0, 6, self.width(), 18), Qt.AlignmentFlag.AlignCenter,
                   _("{v:+.2f} mm  higher", v=self.scale))
        p.drawText(QRectF(0, b.bottom() + 8, self.width(), 18), Qt.AlignmentFlag.AlignCenter,
                   _("{v:+.2f} mm  lower", v=-self.scale))
        ym = self.y_of(0)
        p.setPen(QPen(fg, 1))
        p.drawLine(QPointF(b.right(), ym), QPointF(b.right() + 7, ym))
        gray_c = QColor(fg)
        gray_c.setAlpha(150)
        p.setPen(gray_c)
        p.drawText(QRectF(b.right() + 10, ym - 9, 60, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, _("mean"))

        gap = abs(yh - yl)
        shift = (22 - gap) / 2 if gap < 22 else 0
        for ratio, dy in ((self.hi, -shift), (self.lo, shift)):
            y = self.y_of(ratio)
            p.setPen(QPen(QColor(70, 70, 85), 1.2))
            p.setBrush(QColor(255, 255, 255))
            p.drawRoundedRect(QRectF(b.left() - 6, y - 4, b.width() + 12, 8), 4, 4)
            pill = QRectF(b.right() + 12, y - 10 + dy, 58, 20)
            p.setBrush(win)
            p.setPen(QPen(GRID_COLOR.darker(150), 1))
            p.drawRoundedRect(pill, 6, 6)
            p.setPen(fg)
            p.drawText(pill, Qt.AlignmentFlag.AlignCenter, f"{ratio * self.scale:+.2f}")


# ------------------------------------------------------------------ 3D map
def catmull(p0, p1, p2, p3, t):
    return 0.5 * (2 * p1 + (-p0 + p2) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t * t
                  + (-p0 + 3 * p1 - 3 * p2 + p3) * t ** 3)


class Mesh3D(QWidget):
    def __init__(self):
        super().__init__()
        self.matrix = None
        self.mn = self.mx = None
        self.lo, self.hi, self.hide = -1.0, 1.0, False
        self.zexag = 0.7
        self.style = "columns"
        self.show_values = True
        self.hover = None
        self._tops = []
        self._press = None
        self._fkey = None
        self._fdata = None
        self.yaw = self.pitch = self.zoom = 0.0
        self.reset_view()
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setMinimumSize(400, 360)
        self.btns = []
        for text, fn in ((_("Reset view"), self.reset_view), (_("Top view"), self.top_view), (_("Front view"), self.front_view)):
            b = QPushButton(text, self)
            b.setCursor(Qt.CursorShape.ArrowCursor)
            b.clicked.connect(fn)
            b.setToolTip(_("Camera presets. In Top view X points right and Y points up."))
            self.btns.append(b)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        x = self.width() - 10
        for b in self.btns:
            w = b.sizeHint().width()
            x -= w
            b.move(x, 10)
            x -= 6

    def reset_view(self):
        self.yaw, self.pitch, self.zoom = math.radians(-28), math.radians(40), 1.0
        self.update()

    def top_view(self):
        self.yaw, self.pitch, self.zoom = 0.0, math.radians(88), 1.0
        self.update()

    def front_view(self):
        self.yaw, self.pitch, self.zoom = 0.0, math.radians(14), 1.0
        self.update()

    def set_data(self, matrix, mn, mx):
        self.matrix, self.mn, self.mx = matrix, mn, mx
        self.hover = None
        self._fkey = None
        self.update()

    def set_filter(self, lo, hi, hide):
        self.lo, self.hi, self.hide = lo, hi, hide
        self.update()

    def set_zexag(self, v):
        self.zexag = v
        self.update()

    def set_style(self, name):
        self.style = name
        self.hover = None
        self.update()

    def set_values(self, on):
        self.show_values = on
        self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._press = e.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, e):
        pos = e.position()
        if self._press is not None and e.buttons() & Qt.MouseButton.LeftButton:
            d = pos - self._press
            self._press = pos
            self.yaw += d.x() * 0.010
            self.pitch = min(max(self.pitch + d.y() * 0.006, math.radians(8)), math.radians(89))
            self.update()
            return
        hit = None
        for poly, rc in reversed(self._tops):
            if poly.containsPoint(pos, Qt.FillRule.OddEvenFill):
                hit = rc
                break
        if hit != self.hover:
            self.hover = hit
            self.update()

    def mouseReleaseEvent(self, e):
        self._press = None
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def leaveEvent(self, e):
        self.hover = None
        self.update()

    def wheelEvent(self, e):
        self.zoom = min(4.0, max(0.4, self.zoom * 1.0015 ** e.angleDelta().y()))
        self.update()

    def mouseDoubleClickEvent(self, e):
        self.reset_view()

    def build_fluid(self, ratios, rows, cols):
        key = (id(self.matrix), round(self.zexag, 3))
        if self._fkey == key:
            return self._fdata
        f = max(3, min(8, 36 // max(rows, cols)))
        NR, NC = rows * f + 1, cols * f + 1
        at = lambda r, c: ratios[min(max(r, 0), rows - 1)][min(max(c, 0), cols - 1)]
        zr = []
        for R in range(NR):
            ri = -0.5 + R / f
            i = math.floor(ri)
            t = ri - i
            row = []
            for C in range(NC):
                ci = -0.5 + C / f
                j = math.floor(ci)
                u = ci - j
                vals = [catmull(at(i + di, j - 1), at(i + di, j), at(i + di, j + 1), at(i + di, j + 2), u)
                        for di in (-1, 0, 1, 2)]
                row.append(catmull(*vals, t))
            zr.append(row)
        ze, step = self.zexag, 1.0 / f
        nrm = []
        for R in range(NR - 1):
            row = []
            for C in range(NC - 1):
                z00, z01, z10, z11 = (zr[R][C] * ze, zr[R][C + 1] * ze, zr[R + 1][C] * ze, zr[R + 1][C + 1] * ze)
                dzdx = (z01 + z11 - z00 - z10) / (2 * step)
                dzdy = (z10 + z11 - z00 - z01) / (2 * step)
                n = math.sqrt(dzdx * dzdx + dzdy * dzdy + 1)
                row.append((-dzdx / n, -dzdy / n, 1 / n))
            nrm.append(row)
        self._fkey, self._fdata = key, dict(f=f, NR=NR, NC=NC, zr=zr, nrm=nrm)
        return self._fdata

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pal = self.palette()
        win, fg = pal.color(QPalette.ColorRole.Window), pal.color(QPalette.ColorRole.WindowText)
        p.fillRect(self.rect(), win)
        p.setPen(fg)
        self._tops = []
        if not self.matrix:
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, _("No bed mesh data"))
            return
        m = self.matrix
        s = mesh_stats(m, self.mn, self.mx)
        rows, cols, mean, scale = s["rows"], s["cols"], s["mean"], s["scale"]
        ratios = [[(m[r][c] - mean) / scale for c in range(cols)] for r in range(rows)]
        W, H = self.width(), self.height()
        cyw, syw = math.cos(self.yaw), math.sin(self.yaw)
        cp, sp = math.cos(self.pitch), math.sin(self.pitch)
        ze = self.zexag
        ext = math.hypot(cols, rows) / 2 + 1.7
        unit = self.zoom * 1.0 * min(W / (2 * ext), H / (2 * ext * sp + cp * (2 * ze + 0.8) + 1.2))
        ox, oy = W / 2, H / 2 + 14
        hx, hy = cols / 2, rows / 2
        zb = -(ze + 0.12)
        gray_c = QColor(fg)
        gray_c.setAlpha(160)
        small = QFont(self.font())
        small.setPointSizeF(9.5)
        bold = QFont(small)
        bold.setBold(True)

        def proj(x, y, z):
            x1, y1 = x * cyw - y * syw, x * syw + y * cyw
            return QPointF(ox + x1 * unit, oy - (y1 * sp + z * cp) * unit), y1 * cp - z * sp

        def pt(x, y, z):
            return proj(x, y, z)[0]

        def pill(center, text, color, font):
            """Caption with a soft background so it never gets lost behind lines."""
            fm = QFontMetricsF(font)
            w, h = fm.horizontalAdvance(text) + 12, fm.height() + 4
            cx = min(max(center.x(), w / 2 + 4), W - w / 2 - 4)
            cy = min(max(center.y(), h / 2 + 4), H - h / 2 - 4)
            rect = QRectF(cx - w / 2, cy - h / 2, w, h)
            bg = QColor(win)
            bg.setAlpha(215)
            p.setFont(font)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(rect, 6, 6)
            p.setPen(color)
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

        # ---- height ruler on the farthest corner
        corners = [(sx * (hx + 1.7), sy * (hy + 1.7)) for sx, sy in ((1, 1), (-1, -1))]   # arrow tips live on the other two
        rx, ry = max(corners, key=lambda q: proj(q[0], q[1], 0)[1])
        p.setFont(small)
        p.setPen(QPen(gray_c, 1.2))
        p.drawLine(pt(rx, ry, -ze), pt(rx, ry, ze))
        for rt in (-1, 0, 1):
            a = pt(rx, ry, rt * ze)
            p.setPen(QPen(gray_c, 1.2))
            p.drawLine(QPointF(a.x() - 4, a.y()), QPointF(a.x() + 4, a.y()))
            p.setPen(gray_c)
            p.drawText(QRectF(a.x() + 7, a.y() - 8, 52, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       f"{rt * scale:+.2f}")
        tp = pt(rx, ry, ze)
        pill(QPointF(tp.x(), tp.y() - 20), _("Height, mm"), gray_c, small)

        def draw_glass():
            mg = 0.55
            quad = [pt(-hx - mg, -hy - mg, 0), pt(hx + mg, -hy - mg, 0), pt(hx + mg, hy + mg, 0), pt(-hx - mg, hy + mg, 0)]
            poly = QPolygonF(quad)
            thick = QPolygonF([QPointF(q.x(), q.y() + 5) for q in quad])
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(110, 150, 220, 55))
            p.drawPolygon(thick)
            bb = poly.boundingRect()
            g = QLinearGradient(bb.topLeft(), bb.bottomRight())
            g.setColorAt(0, QColor(150, 200, 255, 70))
            g.setColorAt(0.5, QColor(225, 238, 255, 36))
            g.setColorAt(1, QColor(130, 170, 255, 62))
            p.setPen(QPen(QColor(100, 145, 225, 210), 1.4))
            p.setBrush(QBrush(g))
            p.drawPolygon(poly)
            p.setPen(QPen(QColor(100, 140, 210, 70), 1))
            for i in range(cols + 1):
                p.drawLine(pt(-hx + i, -hy, 0), pt(-hx + i, hy, 0))
            for j in range(rows + 1):
                p.drawLine(pt(-hx, -hy + j, 0), pt(hx, -hy + j, 0))
            p.save()
            path = QPainterPath()
            path.addPolygon(poly)
            path.closeSubpath()
            p.setClipPath(path)
            w, h = bb.width(), bb.height()
            p.setPen(Qt.PenStyle.NoPen)
            for off, wd, al in ((0.10, 0.12, 60), (0.30, 0.05, 40)):
                band = QPolygonF([QPointF(bb.left() + w * off, bb.top()), QPointF(bb.left() + w * (off + wd), bb.top()),
                                  QPointF(bb.left() + w * (off + wd) - h * 0.45, bb.bottom()),
                                  QPointF(bb.left() + w * off - h * 0.45, bb.bottom())])
                p.setBrush(QColor(255, 255, 255, al))
                p.drawPolygon(band)
            p.restore()

        if self.style == "columns":
            self.paint_columns(p, proj, pt, draw_glass, ratios, s, cyw, syw, zb)
        else:
            self.paint_fluid(p, proj, pt, draw_glass, ratios, s, cyw, syw, cp, sp, hx, hy, zb)

        # ---- values on top of the tiles
        if self.show_values and unit >= 20:
            vf = QFont(self.font())
            vf.setPointSizeF(max(6.5, min(12.0, unit * 0.27)))
            p.setFont(vf)
            for r in range(rows):
                for c in range(cols):
                    a = cell_alpha(ratios[r][c], self.lo, self.hi, self.hide)
                    if a <= 0:
                        continue
                    col = dev_color(ratios[r][c])
                    p.setPen(text_color_for(col) if a >= 1 else QColor(fg.red(), fg.green(), fg.blue(), 90))
                    q = pt(c - (cols - 1) / 2, r - (rows - 1) / 2, ratios[r][c] * ze)
                    p.drawText(QRectF(q.x() - 30, q.y() - 8, 60, 16), Qt.AlignmentFlag.AlignCenter,
                               f"{m[r][c] - mean:+.2f}")

        # ---- axes: arrows along the real front / left edges; captions are placed BEYOND the tips
        def arrow(a, b, color, text):
            p.setPen(QPen(color, 2))
            p.drawLine(a, b)
            dx, dy = b.x() - a.x(), b.y() - a.y()
            L = math.hypot(dx, dy) or 1.0
            ux, uy = dx / L, dy / L
            p.drawLine(b, QPointF(b.x() - ux * 9 + uy * 5, b.y() - uy * 9 - ux * 5))
            p.drawLine(b, QPointF(b.x() - ux * 9 - uy * 5, b.y() - uy * 9 + ux * 5))
            fm = QFontMetricsF(bold)
            w, h = fm.horizontalAdvance(text) + 12, fm.height() + 4
            off = abs(ux) * w / 2 + abs(uy) * h / 2 + 12
            pill(QPointF(b.x() + ux * off, b.y() + uy * off), text, color, bold)

        xr = f"X {s['xs'][0]:.0f}→{s['xs'][-1]:.0f}" if s["has_xy"] else "X"
        yr = f"Y {s['ys'][0]:.0f}→{s['ys'][-1]:.0f}" if s["has_xy"] else "Y"
        arrow(pt(-hx, -hy - 0.95, 0), pt(hx, -hy - 0.95, 0), AX_X, xr)
        arrow(pt(-hx - 0.95, -hy, 0), pt(-hx - 0.95, hy, 0), AX_Y, yr)
        for text, (lx, ly) in ((_("FRONT"), (0, -hy - 2.2)), (_("BACK"), (0, hy + 1.5)),
                               (_("LEFT"), (-hx - 2.3, 0)), (_("RIGHT"), (hx + 1.7, 0))):
            pill(pt(lx, ly, 0), text, gray_c, small)

        # ---- hover chip
        if self.hover is not None:
            r, c = self.hover
            pos = f"X{s['xs'][c]:.0f} Y{s['ys'][r]:.0f}" if s["has_xy"] else _("col {c}, row {r}", c=c + 1, r=r + 1)
            rect = QRectF(12, 10, 210, 24)
            p.setBrush(QColor(24, 24, 32, 215))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(rect, 8, 8)
            p.setFont(small)
            p.setPen(QColor(255, 255, 255))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, f"{pos}   {m[r][c] - mean:+.2f} {_('mm')}")

        p.setFont(small)
        p.setPen(gray_c)
        p.drawText(QRectF(12, H - 24, W - 24, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   _("Glass = bed mean level  ·  height ×{ze:.1f}  ·  drag = rotate · wheel = zoom · double-click = reset", ze=ze))

    def paint_columns(self, p, proj, pt, draw_glass, ratios, s, cyw, syw, zb):
        rows, cols = s["rows"], s["cols"]
        ze, hh = self.zexag, 0.46
        lower, upper = [], []
        for r in range(rows):
            for c in range(cols):
                ratio = ratios[r][c]
                a = cell_alpha(ratio, self.lo, self.hi, self.hide)
                if a <= 0:
                    continue
                x, y, zt = c - (cols - 1) / 2, r - (rows - 1) / 2, ratio * ze
                far = proj(x, y, (zt + zb) / 2)[1]
                (upper if zt > 0 else lower).append((far, r, c, x, y, zt, ratio, a))
        lower.sort(key=lambda t: -t[0])
        upper.sort(key=lambda t: -t[0])

        def box(x, y, zl, zh, top, base, a, rc):
            faces = []
            if top:
                faces.append((0, 0, [(x - hh, y - hh, zh), (x + hh, y - hh, zh), (x + hh, y + hh, zh), (x - hh, y + hh, zh)]))
            for nx, ny, pts in (
                (1, 0, [(x + hh, y - hh, zl), (x + hh, y + hh, zl), (x + hh, y + hh, zh), (x + hh, y - hh, zh)]),
                (-1, 0, [(x - hh, y - hh, zl), (x - hh, y + hh, zl), (x - hh, y + hh, zh), (x - hh, y - hh, zh)]),
                (0, 1, [(x - hh, y + hh, zl), (x + hh, y + hh, zl), (x + hh, y + hh, zh), (x - hh, y + hh, zh)]),
                (0, -1, [(x - hh, y - hh, zl), (x + hh, y - hh, zl), (x + hh, y - hh, zh), (x - hh, y - hh, zh)]),
            ):
                if nx * syw + ny * cyw < -1e-6:
                    faces.append((nx, ny, pts))
            for nx, ny, pts in faces:
                poly = QPolygonF([pt(*q) for q in pts])
                if nx == 0 and ny == 0:
                    col = QColor(base)
                    self._tops.append((poly, rc))
                else:
                    dot = max(0.0, (nx * cyw - ny * syw) * -0.5 + (nx * syw + ny * cyw) * -0.85)
                    k = 0.55 + 0.28 * dot
                    col = QColor(int(base.red() * k), int(base.green() * k), int(base.blue() * k))
                col.setAlphaF(a)
                edge = QColor(GRID_COLOR)
                edge.setAlpha(int(GRID_COLOR.alpha() * (1.0 if a >= 1 else 0.5)))
                p.setPen(QPen(edge, 1))
                p.setBrush(col)
                p.drawPolygon(poly)

        for far, r, c, x, y, zt, ratio, a in lower:
            box(x, y, zb, zt if zt <= 0 else 0.0, zt <= 0, dev_color(ratio), a, (r, c))
        draw_glass()
        for far, r, c, x, y, zt, ratio, a in upper:
            box(x, y, 0.0, zt, True, dev_color(ratio), a, (r, c))

        if self.hover is not None:
            for poly, rc in self._tops:
                if rc == self.hover:
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.setPen(QPen(QColor(255, 255, 255), 2.5))
                    p.drawPolygon(poly)
                    p.setPen(QPen(QColor(24, 24, 32), 1))
                    p.drawPolygon(poly)

    def paint_fluid(self, p, proj, pt, draw_glass, ratios, s, cyw, syw, cp, sp, hx, hy, zb):
        rows, cols = s["rows"], s["cols"]
        ze = self.zexag
        d = self.build_fluid(ratios, rows, cols)
        f, NR, NC, zr, nrm = d["f"], d["NR"], d["NC"], d["zr"], d["nrm"]
        X = lambda C: -hx + C / f
        Y = lambda R: -hy + R / f
        L = (-0.35, -0.5, 0.8)
        ln = math.sqrt(sum(v * v for v in L))
        L = tuple(v / ln for v in L)
        Hv = (L[0], L[1] - cp, L[2] + sp)
        hn = math.sqrt(sum(v * v for v in Hv))
        Hv = tuple(v / hn for v in Hv)

        edges = [((0, -1), [(C, 0) for C in range(NC)]), ((0, 1), [(C, NR - 1) for C in range(NC)]),
                 ((-1, 0), [(0, R) for R in range(NR)]), ((1, 0), [(NC - 1, R) for R in range(NR)])]
        for (nx, ny), idx in edges:
            if nx * syw + ny * cyw >= -1e-6:
                continue
            dot = max(0.0, (nx * cyw - ny * syw) * -0.5 + (nx * syw + ny * cyw) * -0.85)
            k = 0.5 + 0.25 * dot
            for (C1, R1), (C2, R2) in zip(idx, idx[1:]):
                za, zc = zr[R1][C1] * ze, zr[R2][C2] * ze
                rat = (zr[R1][C1] + zr[R2][C2]) / 2
                a = cell_alpha(rat, self.lo, self.hi, self.hide)
                if a <= 0:
                    continue
                base = dev_color(rat)
                col = QColor(int(base.red() * k), int(base.green() * k), int(base.blue() * k))
                col.setAlphaF(a)
                p.setPen(QPen(col, 1))
                p.setBrush(col)
                p.drawPolygon(QPolygonF([pt(X(C1), Y(R1), za), pt(X(C2), Y(R2), zc),
                                         pt(X(C2), Y(R2), zb), pt(X(C1), Y(R1), zb)]))

        lower, upper = [], []
        for R in range(NR - 1):
            for C in range(NC - 1):
                z4 = (zr[R][C], zr[R][C + 1], zr[R + 1][C], zr[R + 1][C + 1])
                rat = sum(z4) / 4
                a = cell_alpha(rat, self.lo, self.hi, self.hide)
                if a <= 0:
                    continue
                xc, yc, zc = X(C) + 0.5 / f, Y(R) + 0.5 / f, rat * ze
                far = (xc * syw + yc * cyw) * cp - zc * sp
                (upper if zc > 0 else lower).append((far, R, C, rat, a, xc, yc))
        lower.sort(key=lambda t: -t[0])
        upper.sort(key=lambda t: -t[0])

        def quad(item):
            far, R, C, rat, a, xc, yc = item
            nx, ny, nz = nrm[R][C]
            nxr, nyr = nx * cyw - ny * syw, nx * syw + ny * cyw
            diff = max(0.0, nxr * L[0] + nyr * L[1] + nz * L[2])
            spec = max(0.0, nxr * Hv[0] + nyr * Hv[1] + nz * Hv[2]) ** 28
            base = dev_color(rat)
            k = 0.60 + 0.40 * diff
            col = QColor(min(255, int(base.red() * k + 130 * spec)), min(255, int(base.green() * k + 130 * spec)),
                         min(255, int(base.blue() * k + 130 * spec)))
            col.setAlphaF(a)
            poly = QPolygonF([pt(X(C), Y(R), zr[R][C] * ze), pt(X(C + 1), Y(R), zr[R][C + 1] * ze),
                              pt(X(C + 1), Y(R + 1), zr[R + 1][C + 1] * ze), pt(X(C), Y(R + 1), zr[R + 1][C] * ze)])
            p.setPen(QPen(col, 1))
            p.setBrush(col)
            p.drawPolygon(poly)
            ci = min(cols - 1, max(0, int(math.floor(xc + hx))))
            ri = min(rows - 1, max(0, int(math.floor(yc + hy))))
            self._tops.append((poly, (ri, ci)))

        for it in lower:
            quad(it)
        draw_glass()
        for it in upper:
            quad(it)

        if self.hover is not None:
            r, c = self.hover
            q = pt(c - (cols - 1) / 2, r - (rows - 1) / 2, ratios[r][c] * ze)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(255, 255, 255), 3))
            p.drawEllipse(q, 9, 9)
            p.setPen(QPen(QColor(24, 24, 32), 1.2))
            p.drawEllipse(q, 9, 9)


# ------------------------------------------------------------------ small UI helpers
def gray(text=""):
    lb = QLabel(text)
    lb.setStyleSheet("color: gray;")
    return lb


class KV(QWidget):
    def __init__(self, key_width=110):
        super().__init__()
        self.g = QGridLayout(self)
        self.g.setContentsMargins(0, 0, 0, 0)
        self.g.setHorizontalSpacing(12)
        self.g.setVerticalSpacing(4)
        self.g.setColumnMinimumWidth(0, key_width)
        self.g.setColumnStretch(1, 1)
        self.g.setRowStretch(200, 1)
        self.rows = []

    def set_rows(self, rows):
        while len(self.rows) < len(rows):
            i = len(self.rows)
            k, v = gray(), QLabel()
            v.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.g.addWidget(k, i, 0)
            self.g.addWidget(v, i, 1)
            self.rows.append((k, v))
        for i, (k, v) in enumerate(self.rows):
            if i < len(rows):
                k.setText(rows[i][0])
                v.setText(str(rows[i][1]))
                k.show(); v.show()
            else:
                k.hide(); v.hide()


class TempList(QWidget):
    def __init__(self):
        super().__init__()
        self.g = QGridLayout(self)
        self.g.setContentsMargins(0, 0, 0, 0)
        self.g.setHorizontalSpacing(12)
        self.g.setVerticalSpacing(4)
        self.g.setColumnStretch(0, 1)
        self.rows = []

    def set_rows(self, temps):
        while len(self.rows) < len(temps):
            i = len(self.rows)
            w = (QLabel(), QLabel(), gray(), QLabel())
            bf = w[1].font()
            bf.setBold(True)
            w[1].setFont(bf)
            for j, x in enumerate(w):
                if j in (1, 2):
                    x.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.g.addWidget(x, i, j)
            self.rows.append(w)
        for i, w in enumerate(self.rows):
            if i >= len(temps):
                for x in w:
                    x.hide()
                continue
            label, raw, cur, target, power = temps[i]
            if target is None:
                state, color = "", "gray"
            elif target == 0:
                state, color = (_("Off"), "gray") if cur < 45 else (_("Cooling"), "gray")
            elif abs(cur - target) <= 2:
                state, color = _("Stable"), "#2e9e4f"
            else:
                state, color = (_("Heating"), "#d9941a") if cur < target else (_("Cooling"), "gray")
            w[0].setText(label)
            w[0].setToolTip(raw)
            w[1].setText(f"{cur:.1f} °C")
            w[2].setText(f"→ {target:.0f} °C" if target else "")
            w[3].setText(state)
            w[3].setStyleSheet(f"color: {color};")
            for x in w:
                x.show()


class FanList(QWidget):
    def __init__(self):
        super().__init__()
        self.g = QGridLayout(self)
        self.g.setContentsMargins(0, 0, 0, 0)
        self.g.setHorizontalSpacing(12)
        self.g.setVerticalSpacing(4)
        self.g.setColumnStretch(0, 1)
        self.rows = []

    def set_rows(self, fans):
        while len(self.rows) < len(fans):
            i = len(self.rows)
            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setFixedSize(110, 16)
            rpm = gray()
            rpm.setMinimumWidth(80)
            rpm.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            w = (QLabel(), bar, rpm)
            for j, x in enumerate(w):
                self.g.addWidget(x, i, j)
            self.rows.append(w)
        for i, w in enumerate(self.rows):
            if i >= len(fans):
                for x in w:
                    x.hide()
                continue
            label, raw, val, rpm = fans[i]
            w[0].setText(label)
            w[0].setToolTip(raw)
            w[1].setValue(int(round(val * 100)))
            w[2].setText(_("{n} rpm", n=f"{rpm:.0f}") if rpm else "")
            for x in w:
                x.show()


class StorageBar(QWidget):
    def __init__(self):
        super().__init__()
        self.segs, self.total = [], 0
        self.setFixedHeight(16)

    def set_segments(self, segs, total):
        self.segs, self.total = segs, total
        self.update()

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(0, 0, self.width(), self.height())
        path = QPainterPath()
        path.addRoundedRect(r, 8, 8)
        p.setClipPath(path)
        p.fillRect(r, QColor(128, 128, 140, 55))
        if self.total > 0:
            x = 0.0
            for color, val in self.segs:
                w = r.width() * val / self.total
                if w > 0:
                    p.fillRect(QRectF(x, 0, w, r.height()), QColor(color))
                    x += w


def card(title):
    box = QGroupBox(title)
    lay = QVBoxLayout(box)
    lay.setContentsMargins(14, 12, 14, 10)
    return box, lay


# ------------------------------------------------------------------ main window
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Creality K1C Monitor")
        avail = QGuiApplication.primaryScreen().availableGeometry()
        side = max(700, min(1075, avail.width() - 40, avail.height() - 60))   # 860 px + 25 %
        self.resize(side, side)
        self.setMinimumSize(min(880, side), min(780, side))
        self.settings = QSettings("k1c-monitor", "k1c-monitor")
        self.poller = self.runner = self.cam_worker = self.cam_probe = self.cam_web = None
        self.threads = set()
        self.connected = False
        self.busy = False
        self.cam_wanted = self.cam_running = False
        self.cam_frames, self.cam_t0, self.cam_last = 0, time.time(), None
        self.cam_prev_mode = 0
        self.last_data = self.cache_info = self.cache_storage = None
        self.limits = {"x": (0, 220), "y": (0, 220), "z": (0, 250)}
        self.homed = ""
        self.print_state = None
        self.klippy = "ready"
        self.mesh_sources = {}
        self.mesh_pending = False
        self.cur = None
        self.build_central(self.settings.value("host", "192.168.1.185"), int(self.settings.value("port", DEFAULT_PORT)))
        self.connect_printer()

    # ================= central widget (rebuilt when the language changes)
    def build_central(self, host, port):
        central = QWidget()
        root = QVBoxLayout(central)

        bar = QHBoxLayout()
        bar.addWidget(QLabel(_("Host / IP:")))
        self.host = QLineEdit(host)
        self.host.setFixedWidth(150)
        self.host.returnPressed.connect(self.connect_printer)
        bar.addWidget(self.host)
        bar.addWidget(QLabel(_("Port:")))
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(port)
        self.port.setFixedWidth(76)
        bar.addWidget(self.port)
        self.btn = QPushButton(_("Connect"))
        self.btn.clicked.connect(self.connect_printer)
        bar.addWidget(self.btn)
        self.status = gray(_("● Not connected"))
        bar.addWidget(self.status)
        bar.addStretch()
        bar.addWidget(QLabel(_("Language:")))
        self.lang_cb = QComboBox()
        self.lang_cb.addItems(["English", "Русский"])
        self.lang_cb.setCurrentIndex(1 if LANG == "ru" else 0)
        self.lang_cb.activated.connect(self.on_lang)
        bar.addWidget(self.lang_cb)
        bar.addWidget(QLabel(_("Theme:")))
        self.theme_cb = QComboBox()
        for key, label in (("system", _("System")), ("light", _("Light")), ("dark", _("Dark"))):
            self.theme_cb.addItem(label, key)
        self.theme_cb.setCurrentIndex(max(0, self.theme_cb.findData(self.settings.value("theme", "system"))))
        self.theme_cb.activated.connect(self.on_theme)
        bar.addWidget(self.theme_cb)
        root.addLayout(bar)

        self.banner = QLabel()
        self.banner.setWordWrap(True)
        self.banner.setStyleSheet("background: #b42318; color: white; padding: 6px 10px; border-radius: 6px;")
        self.banner.hide()
        root.addWidget(self.banner)

        self.tabs = QTabWidget()
        root.addWidget(self.tabs)
        self.tabs.addTab(self.build_telemetry(), _("Telemetry"))
        self.tabs.addTab(self.build_mesh_tab(), _("Bed mesh"))
        self.tabs.addTab(self.build_camera_tab(), _("Camera"))
        self.tabs.currentChanged.connect(self.on_tab)
        self.setCentralWidget(central)

    def on_lang(self, i):
        global LANG
        LANG = "ru" if i == 1 else "en"
        self.settings.setValue("lang", LANG)
        QTimer.singleShot(0, self.rebuild_ui)

    def on_theme(self, i):
        mode = self.theme_cb.itemData(i)
        self.settings.setValue("theme", mode)
        apply_theme(QApplication.instance(), mode)

    def rebuild_ui(self):
        tab = self.tabs.currentIndex()
        host, port = self.host.text(), self.port.value()
        stat = self.status.text(), self.status.styleSheet()
        was_cam = self.cam_wanted
        self.cam_stop()
        self.build_central(host, port)
        self.tabs.setCurrentIndex(tab)
        self.status.setText(stat[0]), self.status.setStyleSheet(stat[1])
        self.cam_wanted = was_cam
        if self.poller:
            self.poller.refresh_texts()
        if self.last_data:
            self.render(self.last_data)
        self.render_static()
        self.fill_mesh_combo()
        self.update_controls()

    # ================= tab 1: telemetry
    def build_telemetry(self):
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(4, 4, 4, 4)

        box, bl = card(_("Print"))
        hl = QHBoxLayout()
        self.thumb = QLabel(_("No preview"))
        self.thumb.setFixedSize(150, 150)
        self.thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb.setStyleSheet("border: 1px solid gray; color: gray;")
        hl.addWidget(self.thumb, 0, Qt.AlignmentFlag.AlignTop)
        right = QVBoxLayout()
        self.l_state = QLabel("—")
        sf = self.l_state.font()
        sf.setBold(True)
        sf.setPointSizeF(sf.pointSizeF() * 1.35)
        self.l_state.setFont(sf)
        self.l_file = QLabel("—")
        self.l_file.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setFormat("%p%")
        right.addWidget(self.l_state)
        right.addWidget(self.l_file)
        right.addWidget(self.progress)
        brow = QHBoxLayout()
        self.btn_pause = QPushButton(_("Pause"))
        self.btn_resume = QPushButton(_("Resume"))
        self.btn_cancel = QPushButton(_("Cancel print"))
        self.btn_pause.clicked.connect(lambda: self.print_action("pause"))
        self.btn_resume.clicked.connect(lambda: self.print_action("resume"))
        self.btn_cancel.clicked.connect(lambda: self.print_action("cancel"))
        for b in (self.btn_pause, self.btn_resume, self.btn_cancel):
            brow.addWidget(b)
        self.act_msg = QLabel()
        brow.addWidget(self.act_msg)
        brow.addStretch()
        right.addLayout(brow)
        kvs = QHBoxLayout()
        kvs.setSpacing(24)
        self.print_kv_a, self.print_kv_b = KV(100), KV(100)
        kvs.addWidget(self.print_kv_a, 1)
        kvs.addWidget(self.print_kv_b, 1)
        right.addLayout(kvs)
        hl.addLayout(right, 1)
        bl.addLayout(hl)
        lay.addWidget(box)

        row = QHBoxLayout()                       # temperatures and fans share one row -> same height
        tb, tl = card(_("Temperatures"))
        self.temps = TempList()
        tl.addWidget(self.temps)
        tl.addStretch()
        fb, fl = card(_("Fans"))
        self.fans = FanList()
        fl.addWidget(self.fans)
        fl.addStretch()
        row.addWidget(tb, 1)
        row.addWidget(fb, 1)
        lay.addLayout(row)

        mb, ml = card(_("Maintenance — axis lubrication"))      # full width, one horizontal row
        r = QHBoxLayout()
        r.addWidget(QLabel(_("Passes:")))
        self.m_passes = QSpinBox()
        self.m_passes.setRange(1, 10)
        self.m_passes.setValue(int(self.settings.value("m_passes", 3)))
        r.addWidget(self.m_passes)
        r.addSpacing(8)
        r.addWidget(QLabel(_("Speed:")))
        self.m_speed = QComboBox()
        self.m_speed.addItems([_("Slow"), _("Normal"), _("Fast")])
        self.m_speed.setCurrentIndex(int(self.settings.value("m_speed", 0)))
        r.addWidget(self.m_speed)
        r.addSpacing(8)
        self.m_btn = {}
        for ax in ("z", "x", "y"):
            b = QPushButton(_("Run {a} axis", a=ax.upper()))
            b.clicked.connect(lambda _c=False, a=ax: self.maintenance(a))
            self.m_btn[ax] = b
            r.addWidget(b)
        self.m_stop = QPushButton(_("Stop after this pass"))
        self.m_stop.setEnabled(False)
        self.m_stop.clicked.connect(self.maint_stop)
        r.addWidget(self.m_stop)
        self.m_prog = QProgressBar()
        self.m_prog.setFixedHeight(14)
        self.m_prog.setTextVisible(False)
        r.addWidget(self.m_prog, 1)
        self.m_label = gray()
        self.m_label.setMinimumWidth(90)
        r.addWidget(self.m_label)
        ml.addLayout(r)
        hint = gray(_("Moves the axis over its full travel several times so the grease spreads evenly. "
                      "Not available during a print."))
        hint.setWordWrap(True)
        ml.addWidget(hint)
        lay.addWidget(mb)

        sb, sl = card(_("Storage"))                              # full width, legend in one row
        self.st_head = QLabel(_("Waiting for data…"))
        self.st_bar = StorageBar()
        self.st_legend = QHBoxLayout()
        sl.addWidget(self.st_head)
        sl.addWidget(self.st_bar)
        sl.addLayout(self.st_legend)
        lay.addWidget(sb)

        ib, il = card(_("Printer"))
        c2 = QHBoxLayout()
        c2.setSpacing(30)
        self.kv_device, self.kv_system = KV(110), KV(110)
        c2.addWidget(self.kv_device, 1)
        c2.addWidget(self.kv_system, 1)
        il.addLayout(c2)
        lay.addWidget(ib)
        lay.addStretch(1)

        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.Shape.NoFrame)
        sc.setWidget(inner)
        return sc

    # ================= tab 2: bed mesh
    def build_mesh_tab(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        self.cur = None

        top = QHBoxLayout()
        top.addWidget(QLabel(_("Map:")))
        self.mesh_combo = QComboBox()
        self.mesh_combo.setMinimumWidth(230)
        self.mesh_combo.currentIndexChanged.connect(self.show_mesh)
        self.mesh_combo.activated.connect(lambda _i: self.rangescale.reset())
        top.addWidget(self.mesh_combo)
        b = QPushButton(_("Reload map"))
        b.clicked.connect(self.reload_mesh)
        top.addWidget(b)
        self.btn_calib = QPushButton(_("Calibrate bed mesh"))
        self.btn_calib.clicked.connect(self.calibrate)
        top.addWidget(self.btn_calib)
        top.addStretch()
        self.mesh_stamp = gray()
        top.addWidget(self.mesh_stamp)
        s = QPushButton(_("Save PNG…"))
        s.clicked.connect(self.save_png)
        top.addWidget(s)
        lay.addLayout(top)

        row2 = QHBoxLayout()
        row2.addWidget(QLabel(_("View:")))
        grp = QButtonGroup(page)
        self.btn2d, self.btn3d = QPushButton("2D"), QPushButton("3D")
        for i, bt in enumerate((self.btn2d, self.btn3d)):
            bt.setCheckable(True)
            bt.setFixedWidth(48)
            grp.addButton(bt, i)
            row2.addWidget(bt)
        self.btn2d.setChecked(True)
        grp.idClicked.connect(self.set_view)
        row2.addSpacing(8)
        self.smooth_cb = QCheckBox(_("Smooth colors"))
        self.smooth_cb.toggled.connect(self.on_smooth)
        row2.addWidget(self.smooth_cb)
        self.style_lbl = QLabel(_("Style:"))
        sgrp = QButtonGroup(page)
        self.btn_cols, self.btn_fluid = QPushButton(_("Columns")), QPushButton(_("Fluid"))
        row2.addWidget(self.style_lbl)
        for i, bt in enumerate((self.btn_cols, self.btn_fluid)):
            bt.setCheckable(True)
            bt.setFixedWidth(78)
            sgrp.addButton(bt, i)
            row2.addWidget(bt)
        self.btn_cols.setChecked(True)
        sgrp.idClicked.connect(lambda i: self.mesh3d.set_style("fluid" if i else "columns"))
        self.height_lbl = QLabel(_("Height:"))
        self.height_sl = QSlider(Qt.Orientation.Horizontal)
        self.height_sl.setRange(30, 300)
        self.height_sl.setValue(70)
        self.height_sl.setFixedWidth(90)
        self.height_sl.valueChanged.connect(lambda v: self.mesh3d.set_zexag(v / 100))
        row2.addWidget(self.height_lbl)
        row2.addWidget(self.height_sl)
        self.values_cb = QCheckBox(_("Values"))
        self.values_cb.setChecked(True)
        self.values_cb.toggled.connect(lambda on: self.mesh3d.set_values(on))
        row2.addWidget(self.values_cb)
        row2.addStretch()
        self.hide_cb = QCheckBox(_("Hide faded"))
        self.hide_cb.toggled.connect(lambda _on: self.apply_range())
        row2.addWidget(self.hide_cb)
        rb = QPushButton(_("Reset range"))
        rb.clicked.connect(lambda: self.rangescale.reset())
        row2.addWidget(rb)
        lay.addLayout(row2)

        self.map_area = QWidget()
        ml = QHBoxLayout(self.map_area)
        ml.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget()
        self.mesh = MeshWidget()
        self.mesh3d = Mesh3D()
        self.stack.addWidget(self.mesh)
        self.stack.addWidget(self.mesh3d)
        ml.addWidget(self.stack, 1)
        self.rangescale = RangeScale()
        self.rangescale.changed.connect(lambda lo, hi: self.apply_range())
        ml.addWidget(self.rangescale)
        lay.addWidget(self.map_area, 1)
        self.set_view(0)

        self.range_info = gray()
        lay.addWidget(self.range_info)
        self.stats = QLabel(_("No data"))
        self.stats.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self.stats)
        hint = gray(_("Colour = deviation from the bed's mean height. Drag the two handles on the colour bar "
                      "to fade out cells above / below the chosen range (double-click the bar to reset)."))
        hint.setWordWrap(True)
        lay.addWidget(hint)
        return page

    def set_view(self, i):
        self.stack.setCurrentIndex(i)
        d2, d3 = (i == 0), (i == 1)
        self.smooth_cb.setVisible(d2)
        for w in (self.style_lbl, self.btn_cols, self.btn_fluid, self.height_lbl, self.height_sl, self.values_cb):
            w.setVisible(d3)

    def apply_range(self):
        lo, hi, hide = self.rangescale.lo, self.rangescale.hi, self.hide_cb.isChecked()
        self.mesh.set_filter(lo, hi, hide)
        self.mesh3d.set_filter(lo, hi, hide)
        self.update_range_info()

    def update_range_info(self):
        if not self.cur:
            self.range_info.setText("")
            return
        m, mean, scale = self.cur
        lo, hi = self.rangescale.lo, self.rangescale.hi
        vals = [(v - mean) / scale for r in m for v in r]
        n = sum(1 for x in vals if lo - 1e-6 <= x <= hi + 1e-6)
        self.range_info.setText("" if n == len(vals) else
                                _("Range filter {lo:+.2f} … {hi:+.2f} mm  ·  showing {n} of {t} cells",
                                  lo=lo * scale, hi=hi * scale, n=n, t=len(vals)))

    # ================= tab 3: camera
    def build_camera_tab(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        mode = int(self.settings.value("cam_mode3", 3 if sys.platform == "darwin" else 0))
        self.cam_prev_mode = mode
        r1 = QHBoxLayout()
        r1.addWidget(QLabel(_("Mode:")))
        self.cam_mode = QComboBox()
        self.cam_mode.addItems([_("WebRTC (built-in player)"), _("MJPEG stream"), _("Snapshots (1 per second)"), _("Web page (system web view)")])
        self.cam_mode.setCurrentIndex(mode)
        r1.addWidget(self.cam_mode)
        r1.addWidget(QLabel(_("Port:")))
        self.cam_port = QSpinBox()
        self.cam_port.setRange(1, 65535)
        self.cam_port.setFixedWidth(80)
        r1.addWidget(self.cam_port)
        self.cam_path_lbl = QLabel(_("Path:"))
        r1.addWidget(self.cam_path_lbl)
        self.cam_path = QComboBox()
        self.cam_path.setEditable(True)
        self.cam_path.addItems(["/?action=stream", "/webcam/?action=stream"])
        self.cam_path.setMinimumWidth(180)
        r1.addWidget(self.cam_path, 1)
        lay.addLayout(r1)
        self.cam_load_mode(mode)
        self.cam_path_vis()
        r2 = QHBoxLayout()
        self.cam_btn = QPushButton(_("Start"))
        self.cam_btn.clicked.connect(self.cam_toggle)
        self.cam_detect_btn = QPushButton(_("Auto-detect"))
        self.cam_detect_btn.clicked.connect(self.cam_detect)
        ob, sv = QPushButton(_("Open in browser")), QPushButton(_("Save frame…"))
        ob.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(self.cam_url())))
        sv.clicked.connect(self.cam_save)
        for b in (self.cam_btn, self.cam_detect_btn, ob, sv):
            r2.addWidget(b)
        r2.addStretch()
        self.cam_status = gray(_("Stopped"))
        r2.addWidget(self.cam_status)
        lay.addLayout(r2)
        self.cam_url_lbl = gray()
        self.cam_url_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self.cam_url_lbl)
        self.cam_view = VideoLabel()
        self.cam_stack = QStackedWidget()
        self.cam_stack.addWidget(self.cam_view)
        self.cam_holder = QWidget()                  # native container for the system web view (macOS)
        self.cam_holder.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        self.cam_stack.addWidget(self.cam_holder)
        self.cam_wk = None
        lay.addWidget(self.cam_stack, 1)
        hint = gray(_("The K1C camera is a WebRTC stream (port 8000), decoded inside this app — no browser needed. "
                      "MJPEG / snapshot modes (port 8080) work only if your firmware serves them. "
                      "Streaming stops when you leave this tab — press Start to resume."))
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.cam_port.valueChanged.connect(self.cam_update_url)
        self.cam_path.currentTextChanged.connect(self.cam_update_url)
        self.cam_mode.currentIndexChanged.connect(self.cam_mode_changed)
        self.host.textChanged.connect(self.cam_update_url)
        self.cam_update_url()
        return page

    def cam_path_vis(self):
        for w in (self.cam_path_lbl, self.cam_path):
            w.setVisible(self.cam_mode.currentIndex() not in (0, 3))

    def cam_load_mode(self, mode):
        port, path = CAM_DEFAULTS[mode]
        self.cam_port.setValue(int(self.settings.value(f"cam2_port_{mode}", port)))
        self.cam_path.setCurrentText(self.settings.value(f"cam2_path_{mode}", path))

    def cam_mode_changed(self, idx):
        self.settings.setValue(f"cam2_port_{self.cam_prev_mode}", self.cam_port.value())
        self.settings.setValue(f"cam2_path_{self.cam_prev_mode}", self.cam_path.currentText())
        self.cam_prev_mode = idx
        self.cam_load_mode(idx)
        self.cam_path_vis()
        self.cam_update_url()
        if self.cam_running:                      # switching modes while running restarts the stream
            self.cam_start()

    def cam_url(self):
        idx, path = self.cam_mode.currentIndex(), self.cam_path.currentText().strip()
        if idx in (1, 2) and "action=" in path:
            path = re.sub(r"action=\w+", "action=snapshot" if idx == 2 else "action=stream", path)
        if idx in (1, 2) and path.startswith("http"):
            return path
        host = self.host.text().strip().replace("http://", "").split(":")[0].rstrip("/")
        path = "/" if idx in (0, 3) else (path if path.startswith("/") else "/" + path)
        return f"http://{host}:{self.cam_port.value()}{path}"

    def cam_update_url(self, *_a):
        self.cam_url_lbl.setText("URL: " + self.cam_url())

    def cam_toggle(self):
        self.cam_wanted = not self.cam_running
        self.cam_start() if self.cam_wanted else self.cam_stop()

    def cam_start(self):
        self.cam_stop()
        idx = self.cam_mode.currentIndex()
        for k, v in ((f"cam2_port_{idx}", self.cam_port.value()), (f"cam2_path_{idx}", self.cam_path.currentText()), ("cam_mode3", idx)):
            self.settings.setValue(k, v)
        self.cam_running = True
        self.cam_btn.setText(_("Stop"))
        if idx == 3:
            self.cam_web_start(self.cam_url())
            return
        self.cam_stack.setCurrentIndex(0)
        self.cam_view.show_message(_("Connecting…"))
        self.cam_status.setText(_("Connecting…"))
        url = self.cam_url()
        if idx == 0:
            self.cam_worker = WebRTCWorker(url + "call/webrtc_local")
            self.cam_worker.image.connect(lambda img: self.show_frame(QPixmap.fromImage(img)))
        else:
            self.cam_worker = CameraWorker(url, "snapshot" if idx == 2 else "stream")
            self.cam_worker.frame.connect(self.on_cam_frame)
        self.cam_worker.info.connect(self.on_cam_info)
        self.cam_frames, self.cam_t0 = 0, time.time()
        self.cam_worker.start()

    def cam_stop(self):
        self.cam_web_stop()
        if self.cam_worker:
            self.cam_worker.stop()
            self.cam_worker.wait(5000)
            self.cam_worker = None
        self.cam_running = False
        try:
            self.cam_btn.setText(_("Start"))
            self.cam_status.setText(_("Stopped"))
            self.cam_stack.setCurrentIndex(0)
            self.cam_view.show_message(_("Press Start to view the camera"))
        except RuntimeError:
            pass

    def on_cam_info(self, msg):                   # errors are shown right in the picture area
        self.cam_status.setText(msg)
        if self.cam_view.pm is None:
            self.cam_view.show_message(msg)

    def on_cam_frame(self, data):
        pm = QPixmap()
        if pm.loadFromData(data):
            self.show_frame(pm)

    def show_frame(self, pm):
        self.cam_view.set_frame(pm)
        self.cam_frames += 1
        dt = time.time() - self.cam_t0
        if dt >= 1.0:
            self.cam_status.setText(_("Live · {fps:.0f} fps · {w}×{h}", fps=self.cam_frames / dt, w=pm.width(), h=pm.height()))
            self.cam_frames, self.cam_t0 = 0, time.time()

    def cam_web_start(self, url):
        """Show the printer's own camera page inside the app with the system web engine (macOS: WKWebView = Safari's engine,
        which, unlike Qt's built-in Chromium, can play the printer's H.264 WebRTC)."""
        self.cam_stack.setCurrentIndex(1)
        try:
            if sys.platform != "darwin":
                raise RuntimeError(_("Embedding is available on macOS only"))
            import ctypes
            import objc
            from Foundation import NSURL, NSURLRequest
            from WebKit import WKWebView, WKWebViewConfiguration
            host = objc.objc_object(c_void_p=ctypes.c_void_p(int(self.cam_holder.winId())))
            cfg = WKWebViewConfiguration.alloc().init()
            cfg.setMediaTypesRequiringUserActionForPlayback_(0)
            wv = WKWebView.alloc().initWithFrame_configuration_(host.bounds(), cfg)
            wv.setAutoresizingMask_(18)                    # follow the holder's width and height
            host.addSubview_(wv)
            wv.loadRequest_(NSURLRequest.requestWithURL_(NSURL.URLWithString_(url)))
            self.cam_wk = wv
            self.cam_status.setText(_("Web page: loading…"))
        except Exception as e:
            self.cam_stack.setCurrentIndex(0)
            self.cam_view.show_message(_("Cannot embed the web view ({e}). Opened in your browser instead.", e=e))
            QDesktopServices.openUrl(QUrl(url))

    def cam_web_stop(self):
        if self.cam_wk is not None:
            try:
                self.cam_wk.loadHTMLString_baseURL_("<html></html>", None)   # tears the WebRTC session down
                self.cam_wk.removeFromSuperview()
            except Exception:
                pass
            self.cam_wk = None

    def cam_save(self):
        if not self.cam_view.pm:
            self.cam_status.setText(_("No frame to save yet"))
            return
        path, _f = QFileDialog.getSaveFileName(self, _("Save camera frame"),
                                               datetime.now().strftime("k1c_%Y%m%d_%H%M%S.png"), "PNG (*.png);;JPEG (*.jpg)")
        if path:
            self.cam_view.pm.save(path)

    def cam_detect(self):
        host = self.host.text().strip().replace("http://", "").split(":")[0]
        self.cam_status.setText(_("Looking for the camera…"))
        self.cam_detect_btn.setEnabled(False)
        self.cam_probe = CameraProbe(host, self.port.value())
        self.cam_probe.done.connect(self.on_cam_probe)
        self.cam_probe.start()

    def on_cam_probe(self, res):
        self.cam_detect_btn.setEnabled(True)
        if not res:
            self.cam_status.setText(_("No camera found. Enter the port / path manually."))
            return
        mode, port, path = res
        self.cam_mode.blockSignals(True)
        self.cam_mode.setCurrentIndex(mode)
        self.cam_mode.blockSignals(False)
        self.cam_prev_mode = mode
        self.cam_path_vis()
        self.cam_port.setValue(port)
        self.cam_path.setCurrentText(path)
        self.cam_status.setText(_("Camera found: port {p}, path {path}", p=port, path=path))

    def on_tab(self, i):
        if i != 2 and self.cam_running:           # leaving the tab always stops the camera; press Start to watch again
            self.cam_wanted = False
            self.cam_stop()

    # ================= connection
    def connect_printer(self):
        if self.poller:                      # detach the old poller so its late signals can't override the new link
            old = self.poller
            for sig, slot in ((old.data, self.on_data), (old.failed, self.on_failed)):
                try:
                    sig.disconnect(slot)
                except (TypeError, RuntimeError):
                    pass
            old.stop()
            self.start_thread_keep(old)
            self.poller = None
        self.connected = False
        host = self.host.text().strip().replace("http://", "").rstrip("/")
        if not host:
            return
        if ":" in host:
            host, p = host.split(":", 1)
            if p.isdigit():
                self.port.setValue(int(p))
            self.host.setText(host)
        self.settings.setValue("host", host)
        self.settings.setValue("port", self.port.value())
        self.set_status(_("● Connecting…"), "#d9941a")
        self.poller = Poller(host, self.port.value())
        self.poller.data.connect(self.on_data)
        self.poller.failed.connect(self.on_failed)
        self.poller.start()
        self.update_controls()

    def on_failed(self, msg):
        self.connected = False
        self.set_status("● " + msg, "#d6453b")
        self.update_controls()

    def set_status(self, text, color):
        self.status.setText(text)
        self.status.setStyleSheet(f"color: {color};")

    # ================= live data
    def on_data(self, d):
        self.last_data, self.connected = d, True
        if "info" in d:
            self.cache_info = d["info"]
            self.limits = d["info"].get("limits") or self.limits
        if "storage" in d:
            self.cache_storage = d["storage"]
        self.render(d)
        if "info" in d or "storage" in d:
            self.render_static()
        self.update_mesh_sources(d["mesh"])

    def render(self, d):
        now = datetime.now().strftime("%H:%M:%S")
        self.set_status(_("● Connected · updated {t}", t=now), "#2e9e4f")
        self.print_state, self.homed, self.klippy = d["raw_state"], d["homed"], d["klippy"] or "ready"

        msgs = []
        if d["klippy"] and d["klippy"] != "ready":
            msgs.append(_("Klipper state: {state}", state=_(d["klippy"].capitalize())) + (f" — {d['klippy_msg']}" if d["klippy_msg"] else ""))
        if d["raw_state"] == "error":
            msgs.append(_("Print error") + (f": {d['print_msg']}" if d["print_msg"] else ""))
        self.banner.setText("  ·  ".join(msgs))
        self.banner.setVisible(bool(msgs))

        self.l_state.setText(d["state"])
        has_file = bool(d["filename"])
        self.l_file.setText(d["filename"] or _("No active job"))
        self.progress.setValue(int(d["progress"] * 1000) if has_file else 0)

        rows = []
        z = f"{d['z']:.2f} {_('mm')}" + (_(" of {h:.2f}", h=d["object_height"]) if d["object_height"] else "")
        if d["total_layer"]:
            z = f"{d['layer'] or '?'} / {d['total_layer']} · " + z
        rows.append((_("Layer / height"), z))
        if has_file:
            rows.append((_("Elapsed"), fmt_dur(d["elapsed"])))
            rows.append((_("Remaining"), "~" + fmt_dur(d["remaining"]) if d["remaining"] is not None else "—"))
            if d["remaining"] is not None and d["raw_state"] == "printing":
                rows.append((_("Finish at"), (datetime.now() + timedelta(seconds=d["remaining"])).strftime("%H:%M")))
        if d["filament"]:
            rows.append((_("Filament used"), f"{d['filament'] / 1000:.2f} {_('m')}"))
        if d["speed"] is not None and d["flow"] is not None:
            rows.append((_("Speed / flow"), f"{d['speed'] * 100:.0f}% / {d['flow'] * 100:.0f}%"))
        if d["slicer"]:
            rows.append((_("Slicer"), d["slicer"]))
        half = (len(rows) + 1) // 2
        self.print_kv_a.set_rows(rows[:half])
        self.print_kv_b.set_rows(rows[half:])

        if "thumb" in d:
            pm = QPixmap()
            if d["thumb"] and pm.loadFromData(d["thumb"]):
                self.thumb.setPixmap(pm.scaled(146, 146, Qt.AspectRatioMode.KeepAspectRatio,
                                               Qt.TransformationMode.SmoothTransformation))
            else:
                self.thumb.setPixmap(QPixmap())
                self.thumb.setText(_("No preview"))
        self.temps.set_rows(d["temps"])
        self.fans.set_rows(d["fans"])
        if self.mesh_pending:
            self.mesh_pending = False
            self.mesh_stamp.setText(_("Reloaded {t}", t=now))
        self.update_controls()

    def render_static(self):
        if self.cache_info:
            self.kv_device.set_rows(self.cache_info["device"])
            self.kv_system.set_rows(self.cache_info["system"])
        if self.cache_storage:
            self.show_storage(self.cache_storage)

    def show_storage(self, st):
        gc, tl, ot = st["gcode"], st["timelapse"], st["other"]
        used, total, free = st["used"], st["total"], st["free"]
        rest = max((used or 0) - gc[0] - tl[0], 0) if used is not None else ot[0]
        segs = [("#6366F1", gc[0]), ("#FBBF24", tl[0]), ("#94A3B8", rest)]
        if total:
            self.st_head.setText(_("Free <b>{free}</b> of {total}  ·  {pct:.0f}% used",
                                   free=fmt_size(free), total=fmt_size(total), pct=(used or 0) / total * 100))
            self.st_bar.set_segments(segs, total)
        else:
            self.st_head.setText(_("Disk usage is not reported by this Moonraker — showing file sizes only"))
            self.st_bar.set_segments(segs, sum(v for _c, v in segs))
        while self.st_legend.count():
            it = self.st_legend.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        files = lambda size, n: _("{size} · {n} file", size=fmt_size(size), n=n) if n == 1 else _("{size} · {n} files", size=fmt_size(size), n=n)
        tl_txt = (files(tl[0], tl[1]) if (tl[1] or st["has_tl_root"])
                  else _("not exposed by Moonraker"))
        items = [("#6366F1", _("G-code"), files(gc[0], gc[1])),
                 ("#FBBF24", _("Timelapse"), tl_txt),
                 ("#94A3B8", _("System & other"), fmt_size(rest))]
        if total:
            items.append(("#CBD5E1", _("Free"), fmt_size(free)))
        for i, (color, name, val) in enumerate(items):
            lb = QLabel(f"<span style='color:{color}'>●</span> {name} <b>{val}</b>")
            lb.setTextFormat(Qt.TextFormat.RichText)
            self.st_legend.addWidget(lb)
            self.st_legend.addStretch()

    # ================= controls: print / calibration / maintenance
    def idle(self):
        return self.connected and self.print_state not in ("printing", "paused") and self.klippy == "ready"

    def update_controls(self):
        try:
            st, busy = self.print_state, self.busy
            self.btn_pause.setEnabled(self.connected and st == "printing" and not busy)
            self.btn_resume.setEnabled(self.connected and st == "paused" and not busy)
            self.btn_cancel.setEnabled(self.connected and st in ("printing", "paused") and not busy)
            ok = self.idle() and not busy
            tip = "" if ok else _("Available only when the printer is idle and Klipper is ready.")
            for b in list(self.m_btn.values()) + [self.btn_calib]:
                b.setEnabled(ok)
                b.setToolTip(tip)
        except RuntimeError:
            pass

    def start_thread(self, th):
        self.start_thread_keep(th)
        th.start()

    def start_thread_keep(self, th):
        """Keep a Python reference until the thread has really finished (Qt crashes if a running QThread is freed)."""
        self.threads.add(th)
        th.finished.connect(lambda t=th: self.threads.discard(t))

    def print_action(self, kind):
        if not self.poller:
            return
        if kind == "cancel":
            if QMessageBox.question(self, _("Cancel print"), _("Cancel the current print? This cannot be undone."),
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                    QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
        label = {"pause": _("Pause"), "resume": _("Resume"), "cancel": _("Cancel print")}[kind]
        for b in (self.btn_pause, self.btn_resume, self.btn_cancel):
            b.setEnabled(False)
        self.act_msg.setStyleSheet("color: gray;")
        self.act_msg.setText("…")
        a = Action(self.poller.mr.base, f"/printer/print/{kind}")
        a.done.connect(lambda ok, msg, lb=label: self.on_action_done(lb, ok, msg))
        self.start_thread(a)

    def on_action_done(self, label, ok, msg):
        try:
            if ok:
                self.act_msg.setStyleSheet("color: #2e9e4f;")
                self.act_msg.setText(_("Sent: {a}", a=label))
                QTimer.singleShot(6000, self.clear_act_msg)
            else:
                self.act_msg.setStyleSheet("color: #d6453b;")
                self.act_msg.setText(_("Failed: {a}", a=label))
                QMessageBox.warning(self, _("Command failed"), friendly_error(msg))
            self.update_controls()
        except RuntimeError:
            pass

    def clear_act_msg(self):
        try:
            self.act_msg.setText("")
        except RuntimeError:
            pass

    def start_runner(self, steps, kind):
        self.busy = True
        self.update_controls()
        self.m_stop.setEnabled(kind == "maint")
        self.runner = ScriptRunner(self.poller.mr.base, steps)
        self.runner.progress.connect(lambda i, n, lb: self.on_runner_progress(kind, i, n, lb))
        self.runner.done.connect(lambda ok, msg: self.on_runner_done(kind, ok, msg))
        self.start_thread(self.runner)

    def on_runner_progress(self, kind, i, n, label):
        if kind == "maint":
            self.m_prog.setRange(0, n)
            self.m_prog.setValue(i)
            self.m_label.setText(label)
        else:
            self.mesh_stamp.setText(_("Calibrating… this takes a few minutes. Do not touch the printer."))

    def on_runner_done(self, kind, ok, msg):
        self.busy = False
        try:
            self.m_stop.setEnabled(False)
            if kind == "maint":
                self.m_prog.setValue(self.m_prog.maximum() if ok else 0)
                self.m_label.setText(_("Done") if ok and msg != "stopped" else (_("Stopped") if ok else _("Failed")))
            else:
                self.mesh_stamp.setText(_("Calibration finished {t}", t=datetime.now().strftime("%H:%M:%S")) if ok else "")
            if ok:
                if kind == "calib" and self.poller:
                    self.mesh_pending = False
                    self.poller.refresh()
            else:
                QMessageBox.warning(self, _("Command failed"), friendly_error(msg))
            self.update_controls()
        except RuntimeError:
            pass

    def calibrate(self):
        if not self.poller:
            return
        if not self.idle():
            QMessageBox.warning(self, _("Bed mesh calibration"),
                                _("Calibration is not possible right now: the printer must be idle and Klipper ready "
                                  "(not printing, not paused, no errors)."))
            return
        if QMessageBox.question(self, _("Bed mesh calibration"),
                                _("Start bed mesh calibration?\n\nThe printer will home (if needed) and probe the bed. "
                                  "It can take several minutes. Make sure the nozzle is clean and the build plate is clear."),
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        script = ("BED_MESH_CALIBRATE" if "xyz" in (self.homed or "") else "G28\nBED_MESH_CALIBRATE")
        self.mesh_stamp.setText(_("Calibrating… this takes a few minutes. Do not touch the printer."))
        self.start_runner([(_("Calibrating…"), script, True)], "calib")

    def lube_steps(self, axis, passes, spd):
        xs, ys, zs = self.limits["x"], self.limits["y"], self.limits["z"]
        mx, my = (xs[0] + xs[1]) / 2, (ys[0] + ys[1]) / 2
        F = int(spd * 60)
        pre = [] if "xyz" in (self.homed or "") else ["G28"]
        pre.append("G90")
        if axis == "z":
            lo, hi = zs[0] + 10, zs[1] - 10
            pre += [f"G1 X{mx:.0f} Y{my:.0f} F6000", f"G1 Z{lo:.0f} F{F}"]
            a, b, park = f"G1 Z{hi:.0f} F{F}", f"G1 Z{lo:.0f} F{F}", f"G1 Z{min(50, hi):.0f} F{F}"
        elif axis == "x":
            lo, hi = xs[0] + 5, xs[1] - 5
            pre += [f"G1 Z{min(50, zs[1] - 10):.0f} F600", f"G1 Y{my:.0f} F6000", f"G1 X{lo:.0f} F6000"]
            a, b, park = f"G1 X{hi:.0f} F{F}", f"G1 X{lo:.0f} F{F}", f"G1 X{mx:.0f} F6000"
        else:
            lo, hi = ys[0] + 5, ys[1] - 5
            pre += [f"G1 Z{min(50, zs[1] - 10):.0f} F600", f"G1 X{mx:.0f} F6000", f"G1 Y{lo:.0f} F6000"]
            a, b, park = f"G1 Y{hi:.0f} F{F}", f"G1 Y{lo:.0f} F{F}", f"G1 Y{my:.0f} F6000"
        steps = [(_("Preparing…"), "\n".join(pre), False)]
        for i in range(passes):
            steps.append((_("Pass {i}/{n}", i=i + 1, n=passes), f"{a}\n{b}", False))
        steps.append((_("Parking…"), park, True))
        return steps, (lo, hi)

    def maintenance(self, axis):
        if not self.poller:
            return
        if not self.idle():
            QMessageBox.warning(self, _("Maintenance"), _("Available only when the printer is idle and Klipper is ready."))
            return
        passes, si = self.m_passes.value(), self.m_speed.currentIndex()
        spd = {"z": (6, 10, 16), "x": (50, 100, 200), "y": (50, 100, 200)}[axis][si]
        steps, (lo, hi) = self.lube_steps(axis, passes, spd)
        if QMessageBox.question(self, _("Maintenance"),
                                _("Run the {a} axis over {lo:.0f}…{hi:.0f} mm, {n} passes at {v} mm/s?\n\n"
                                  "Make sure nothing blocks the axis and the build plate is clear.",
                                  a=axis.upper(), lo=lo, hi=hi, n=passes, v=spd),
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        self.settings.setValue("m_passes", passes)
        self.settings.setValue("m_speed", si)
        self.m_prog.setRange(0, len(steps))
        self.m_prog.setValue(0)
        self.start_runner(steps, "maint")

    def maint_stop(self):
        if self.runner:
            self.runner.stop()
            self.m_label.setText(_("Stopping after this pass…"))
            self.m_stop.setEnabled(False)

    # ================= bed mesh data
    def reload_mesh(self):
        if self.poller:
            self.mesh_pending = True
            self.mesh_stamp.setText(_("Reloading…"))
            self.poller.refresh()

    def mesh_label(self, key, src):
        n = src["name"] or _("unnamed")
        return {"loaded": _("Loaded ({n})", n=n), "saved": _("Saved profile '{n}'", n=n),
                "config": _("Profile '{n}' (from config)", n=n)}[src["kind"]]

    def update_mesh_sources(self, sources):
        if sources == self.mesh_sources:
            return
        self.mesh_sources = sources
        self.fill_mesh_combo()

    def fill_mesh_combo(self):
        current = self.mesh_combo.currentData()
        self.mesh_combo.blockSignals(True)
        self.mesh_combo.clear()
        for key, src in self.mesh_sources.items():
            self.mesh_combo.addItem(self.mesh_label(key, src), key)
        idx = self.mesh_combo.findData(current)
        self.mesh_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.mesh_combo.blockSignals(False)
        self.show_mesh()

    def show_mesh(self):
        src = self.mesh_sources.get(self.mesh_combo.currentData())
        if not src or not src["matrix"]:
            self.mesh.set_data(None, None, None)
            self.mesh3d.set_data(None, None, None)
            self.cur = None
            self.update_range_info()
            self.stats.setText(_("No loaded or saved bed mesh on the printer. "
                                 "Press “Calibrate bed mesh”, or run BED_MESH_CALIBRATE on the printer and then “Reload map”."))
            return
        self.mesh.set_data(src["matrix"], src["mn"], src["mx"])
        self.mesh3d.set_data(src["matrix"], src["mn"], src["mx"])
        s = mesh_stats(src["matrix"], src["mn"], src["mx"])
        self.cur = (src["matrix"], s["mean"], s["scale"])
        self.rangescale.set_scale(s["scale"])
        self.apply_range()
        mm = _("mm")

        def where(v, r, c):
            pos = f"X{s['xs'][c]:.0f} Y{s['ys'][r]:.0f}" if s["has_xy"] else _("col {c}, row {r}", c=c + 1, r=r + 1)
            return f"{v - s['mean']:+.2f} {mm} @ {pos}"

        def tilt(v, neg, pos):
            return _("none") if abs(v) < 0.005 else f"{abs(v):.2f} {mm}, {_(pos if v > 0 else neg)}"

        def cellhtml(title, value):
            return f"<td style='padding-right:18px'><span style='color:gray'>{title}</span><br><b>{value}</b></td>"

        self.stats.setText(
            "<table cellspacing='4'><tr>"
            + cellhtml(_("Rating"), f"<span style='color:{s['color']}'>{_(s['grade'])}</span>")
            + cellhtml(_("Range (max − min)"), f"{s['rng']:.2f} {mm}")
            + cellhtml(_("Std deviation"), f"{s['sd']:.2f} {mm}")
            + cellhtml(_("Grid"), _("{c} × {r} points", c=s["cols"], r=s["rows"]))
            + "</tr><tr>"
            + cellhtml(_("▲ Highest"), where(*s["hi"]))
            + cellhtml(_("▼ Lowest"), where(*s["lo"]))
            + cellhtml(_("Tilt X"), tilt(s["tilt_x"], "left edge higher", "right edge higher"))
            + cellhtml(_("Tilt Y"), tilt(s["tilt_y"], "front edge higher", "back edge higher"))
            + "</tr></table>")

    def on_smooth(self, on):
        self.mesh.smooth = on
        self.mesh.update()

    def save_png(self):
        path, _f = QFileDialog.getSaveFileName(self, _("Save bed mesh"), "bed_mesh.png", "PNG (*.png)")
        if path:
            self.map_area.grab().save(path)

    def closeEvent(self, e):
        self.cam_wanted = False
        self.cam_stop()
        for th in (self.runner,):
            if th and th.isRunning():
                th.stop()
        if self.poller:
            self.poller.stop()
        for th in list(self.threads) + ([self.poller] if self.poller else []):
            th.wait(3000)
        super().closeEvent(e)


# ------------------------------------------------------------------ Russian translation
RU = {
    "Web page (system web view)": "Веб-страница (системный движок)",
    "Embedding is available on macOS only": "Встраивание доступно только в macOS",
    "Web page: loading…": "Веб-страница: загрузка…",
    "Cannot embed the web view ({e}). Opened in your browser instead.": "Не удалось встроить веб-вид ({e}). Страница открыта в браузере.",
    "No video frames for 10 s (ICE: {ice}, link: {link}, RTP packets: {n}, bytes: {b})": "Нет видеокадров 10 с (ICE: {ice}, связь: {link}, RTP-пакетов: {n}, байт: {b})",
    "The printer's answer has a video codec this app cannot decode: {c}": "В ответе принтера видеокодек, который приложение не умеет декодировать: {c}",
    "WebRTC (built-in player)": "WebRTC (встроенный плеер)",
    "WebRTC needs the 'aiortc' package: python -m pip install aiortc numpy": "Для WebRTC нужен пакет aiortc: python -m pip install aiortc numpy",
    "The K1C camera is a WebRTC stream (port 8000), decoded inside this app — no browser needed. MJPEG / snapshot modes (port 8080) work only if your firmware serves them. Streaming stops when you leave this tab — press Start to resume.":
        "Камера K1C отдаёт WebRTC-поток (порт 8000), он декодируется внутри приложения — браузер не нужен. Режимы MJPEG / снимки (порт 8080) работают, только если прошивка их отдаёт. Трансляция останавливается при уходе с вкладки — нажмите «Старт», чтобы продолжить.",
    "{h} h {m:02d} min": "{h} ч {m:02d} мин",
    "{m} min": "{m} мин",
    "{d} d {h} h {m} min": "{d} д {h} ч {m} мин",
    "{h} h {m} min": "{h} ч {m} мин",
    "Unknown error": "Неизвестная ошибка",
    "mm": "мм",
    "{n} jobs · {h:.0f} h · {m:.0f} m": "{n} печатей · {h:.0f} ч · {m:.0f} м",
    "Press Start to view the camera": "Нажмите «Старт», чтобы увидеть камеру",
    "X, mm  →": "X, мм  →",
    "Y, mm  ↑": "Y, мм  ↑",
    "FRONT of printer": "ПЕРЕД принтера",
    "BACK": "ЗАД",
    "{v:+.2f} mm  higher": "{v:+.2f} мм  выше",
    "{v:+.2f} mm  lower": "{v:+.2f} мм  ниже",
    "mean": "среднее",
    "Height, mm": "Высота, мм",
    "Glass = bed mean level  ·  height ×{ze:.1f}  ·  drag = rotate · wheel = zoom · double-click = reset":
        "Стекло = средний уровень стола  ·  высота ×{ze:.1f}  ·  тяните = вращать · колесо = масштаб · двойной клик = сброс",
    "Connect": "Подключиться",
    "● Not connected": "● Не подключено",
    "Telemetry": "Телеметрия",
    "Bed mesh": "Карта стола",
    "Camera": "Камера",
    "Print": "Печать",
    "No preview": "Нет превью",
    "Pause": "Пауза",
    "Resume": "Продолжить",
    "Cancel print": "Отменить печать",
    "Temperatures": "Температуры",
    "Maintenance — axis lubrication": "Обслуживание — смазка осей",
    "Stop after this pass": "Стоп после этого прохода",
    "Moves the axis over its full travel several times so the grease spreads evenly. Not available during a print.":
        "Прогоняет ось на всю длину несколько раз, чтобы смазка распределилась равномерно. Недоступно во время печати.",
    "Fans": "Вентиляторы",
    "Storage": "Память",
    "Waiting for data…": "Ожидание данных…",
    "Printer": "Принтер",
    "Reload map": "Обновить карту",
    "Calibrate bed mesh": "Калибровать карту стола",
    "Save PNG…": "Сохранить PNG…",
    "Smooth colors": "Плавные цвета",
    "Style:": "Стиль:",
    "Height:": "Высота:",
    "Values": "Значения",
    "Hide faded": "Скрыть блёклые",
    "Reset range": "Сбросить диапазон",
    "No data": "Нет данных",
    "Colour = deviation from the bed's mean height. Drag the two handles on the colour bar to fade out cells above / below the chosen range (double-click the bar to reset).":
        "Цвет = отклонение от средней высоты стола. Двигайте два ползунка на цветовой шкале, чтобы сделать полупрозрачными ячейки выше / ниже выбранного диапазона (двойной клик по шкале — сброс).",
    "Start": "Старт",
    "Auto-detect": "Автопоиск",
    "Open in browser": "Открыть в браузере",
    "Save frame…": "Сохранить кадр…",
    "Stopped": "Остановлено",
    "The K1C serves its camera as a WebRTC player (usually port 8000) — that is the default mode here. If the picture stays black, use “Open in browser”, or try the MJPEG modes (port 8080). Streaming stops when you leave this tab — press Start to resume.":
        "K1C отдаёт камеру как WebRTC-плеер (обычно порт 8000) — это режим по умолчанию. Если картинка остаётся чёрной, нажмите «Открыть в браузере» или попробуйте режимы MJPEG (порт 8080). Трансляция останавливается при уходе с вкладки — нажмите «Старт», чтобы продолжить.",
    "Stop": "Стоп",
    "Connecting…": "Подключение…",
    "Save camera frame": "Сохранить кадр камеры",
    "Looking for the camera…": "Ищу камеру…",
    "● Connecting…": "● Подключение…",
    "● Connected · updated {t}": "● Подключено · обновлено {t}",
    "{size} · {n} files": "{size} · файлов: {n}",
    "{size} · {n} file": "{size} · файлов: {n}",
    "not exposed by Moonraker": "Moonraker не отдаёт данные",
    "Calibrating… this takes a few minutes. Do not touch the printer.": "Калибровка… это займёт несколько минут. Не трогайте принтер.",
    "unnamed": "без имени",
    "Save bed mesh": "Сохранить карту стола",
    "Name": "Имя",
    "Manufacturer": "Производитель",
    "Model": "Модель",
    "Klipper state": "Состояние Klipper",
    "Kinematics": "Кинематика",
    "Build volume": "Область печати",
    "Nozzle": "Сопло",
    "Max speed / accel": "Макс. скорость / ускорение",
    "Print history": "История печати",
    "OS": "ОС",
    "CPU": "Процессор",
    "RAM used": "Занято RAM",
    "Uptime": "Время работы",
    "No bed mesh data": "Нет данных карты стола",
    "LEFT": "ЛЕВО",
    "RIGHT": "ПРАВО",
    "Reset view": "Сброс вида",
    "Top view": "Вид сверху",
    "Front view": "Вид спереди",
    "Camera presets. In Top view X points right and Y points up.": "Пресеты камеры. В виде сверху X направлена вправо, Y — вверх.",
    "FRONT": "ПЕРЕД",
    "col {c}, row {r}": "столбец {c}, строка {r}",
    "Host / IP:": "Хост / IP:",
    "Port:": "Порт:",
    "Language:": "Язык:",
    "Theme:": "Тема:",
    "System": "Системная",
    "Light": "Светлая",
    "Dark": "Тёмная",
    "Passes:": "Проходов:",
    "Speed:": "Скорость:",
    "Slow": "Медленно",
    "Normal": "Обычно",
    "Fast": "Быстро",
    "Run {a} axis": "Ось {a}",
    "Map:": "Карта:",
    "View:": "Вид:",
    "Columns": "Столбцы",
    "Fluid": "Жидкость",
    "Range filter {lo:+.2f} … {hi:+.2f} mm  ·  showing {n} of {t} cells":
        "Фильтр диапазона {lo:+.2f} … {hi:+.2f} мм  ·  показано {n} из {t} ячеек",
    "Mode:": "Режим:",
    "Web player (WebRTC, embedded)": "Веб-плеер (WebRTC, встроенный)",
    "MJPEG stream": "Поток MJPEG",
    "Snapshots (1 per second)": "Снимки (1 в секунду)",
    "Path:": "Путь:",
    "Live · {fps:.0f} fps · {w}×{h}": "Эфир · {fps:.0f} к/с · {w}×{h}",
    "No frame to save yet": "Пока нет кадра для сохранения",
    "Camera found: port {p}, path {path}": "Камера найдена: порт {p}, путь {path}",
    "No camera found. Enter the port / path manually.": "Камера не найдена. Введите порт / путь вручную.",
    "No active job": "Нет активного задания",
    " of {h:.2f}": " из {h:.2f}",
    "Layer / height": "Слой / высота",
    "Reloaded {t}": "Обновлено {t}",
    "Free <b>{free}</b> of {total}  ·  {pct:.0f}% used": "Свободно <b>{free}</b> из {total}  ·  занято {pct:.0f}%",
    "Disk usage is not reported by this Moonraker — showing file sizes only":
        "Этот Moonraker не сообщает занятость диска — показаны только размеры файлов",
    "G-code": "G-код",
    "Timelapse": "Таймлапсы",
    "System & other": "Система и прочее",
    "Available only when the printer is idle and Klipper is ready.": "Доступно, только когда принтер простаивает и Klipper готов.",
    "Bed mesh calibration": "Калибровка карты стола",
    "Calibration is not possible right now: the printer must be idle and Klipper ready (not printing, not paused, no errors).":
        "Сейчас калибровка невозможна: принтер должен простаивать, а Klipper быть готовым (нет печати, нет паузы, нет ошибок).",
    "Start bed mesh calibration?\n\nThe printer will home (if needed) and probe the bed. It can take several minutes. Make sure the nozzle is clean and the build plate is clear.":
        "Запустить калибровку карты стола?\n\nПринтер выполнит парковку осей (если нужно) и пройдёт по столу щупом. Это может занять несколько минут. Убедитесь, что сопло чистое, а на столе ничего нет.",
    "Preparing…": "Подготовка…",
    "Parking…": "Парковка…",
    "Maintenance": "Обслуживание",
    "Run the {a} axis over {lo:.0f}…{hi:.0f} mm, {n} passes at {v} mm/s?\n\nMake sure nothing blocks the axis and the build plate is clear.":
        "Прогнать ось {a} в диапазоне {lo:.0f}…{hi:.0f} мм, проходов: {n}, скорость {v} мм/с?\n\nУбедитесь, что ничто не мешает оси и на столе ничего нет.",
    "Stopping after this pass…": "Остановка после этого прохода…",
    "Reloading…": "Обновление…",
    "Loaded ({n})": "Загруженная ({n})",
    "Saved profile '{n}'": "Сохранённый профиль «{n}»",
    "Profile '{n}' (from config)": "Профиль «{n}» (из конфига)",
    "No loaded or saved bed mesh on the printer. Press “Calibrate bed mesh”, or run BED_MESH_CALIBRATE on the printer and then “Reload map”.":
        "На принтере нет ни загруженной, ни сохранённой карты стола. Нажмите «Калибровать карту стола» или выполните BED_MESH_CALIBRATE на принтере, затем «Обновить карту».",
    "none": "нет",
    "Connection failed: {e}": "Не удалось подключиться: {e}",
    "mm/s": "мм/с",
    "mm/s²": "мм/с²",
    "MB": "МБ",
    "{n} rpm": "{n} об/мин",
    "QtWebEngine is not installed — use “Open in browser” or an MJPEG mode.":
        "QtWebEngine не установлен — используйте «Открыть в браузере» или режим MJPEG.",
    "Embedded player unavailable": "Встроенный плеер недоступен",
    "Web player: loading…": "Веб-плеер: загрузка…",
    "Klipper state: {state}": "Состояние Klipper: {state}",
    "Print error": "Ошибка печати",
    "Elapsed": "Прошло",
    "Remaining": "Осталось",
    "Filament used": "Расход филамента",
    "Speed / flow": "Скорость / поток",
    "Slicer": "Слайсер",
    "Free": "Свободно",
    "Cancel the current print? This cannot be undone.": "Отменить текущую печать? Это действие нельзя отменить.",
    "Sent: {a}": "Отправлено: {a}",
    "Failed: {a}": "Ошибка: {a}",
    "Command failed": "Команда не выполнена",
    "Calibrating…": "Калибровка…",
    "Pass {i}/{n}": "Проход {i}/{n}",
    "Connection error: {e}": "Ошибка связи: {e}",
    "Error: {e}": "Ошибка: {e}",
    "Stream error: {e} — retrying…": "Ошибка потока: {e} — повтор…",
    "Finish at": "Закончится в",
    "Done": "Готово",
    "Calibration finished {t}": "Калибровка завершена {t}",
    "Tilt Y": "Перекос по Y",
    "Off": "Выкл",
    "Cooling": "Остывает",
    "Stable": "Держит",
    "m": "м",
    "Failed": "Ошибка",
    "Tilt X": "Перекос по X",
    "Heating": "Нагрев…",
    "▼ Lowest": "▼ Самая низкая",
    "▲ Highest": "▲ Самая высокая",
    "Grid": "Сетка",
    "{c} × {r} points": "{c} × {r} точек",
    "Std deviation": "Среднекв. отклонение",
    "Range (max − min)": "Разброс (макс − мин)",
    "Rating": "Оценка",
    "Bed": "Стол",
    "Chamber air": "Воздух в камере",
    "Main board (MCU)": "Главная плата (MCU)",
    "Host CPU": "Процессор принтера",
    "Part cooling fan": "Обдув модели",
    "Auxiliary fan (side)": "Боковой обдув (доп.)",
    "Chamber fan (rear)": "Вентилятор камеры (задний)",
    "Hotend fan": "Вентилятор хотэнда",
    "Board fan": "Вентилятор платы",
    "MCU (main)": "MCU (главный)",
    "MCU (toolhead)": "MCU (голова)",
    "MCU (leveling)": "MCU (автоуровень)",
    "Printing": "Печатает",
    "Paused": "Пауза",
    "Standby": "Ожидание",
    "Complete": "Печать завершена",
    "Cancelled": "Печать отменена",
    "Error": "Ошибка",
    "B": "Б", "KB": "КБ", "GB": "ГБ", "TB": "ТБ",
    "Ready": "Готов",
    "Startup": "Запуск",
    "Shutdown": "Аварийный останов",
    "Excellent": "Отлично",
    "Good": "Хорошо",
    "Noticeable tilt": "Заметный перекос",
    "Strong tilt": "Сильный перекос",
    "left edge higher": "левый край выше",
    "right edge higher": "правый край выше",
    "front edge higher": "передний край выше",
    "back edge higher": "задний край выше",
    "Axes are not homed. Home the printer first.": "Оси не припаркованы. Сначала выполните парковку (Home).",
    "Klipper is not ready.": "Klipper не готов.",
    "Klipper is in a shutdown state. Restart the firmware on the printer.": "Klipper в состоянии аварийного останова. Перезапустите прошивку на принтере.",
    "Klipper is disconnected from Moonraker.": "Klipper отключён от Moonraker.",
    "The printer is busy printing.": "Принтер занят печатью.",
    "The printer is already doing this.": "Принтер уже выполняет это.",
    "There is no active print.": "Нет активной печати.",
    "Requested move is out of range.": "Запрошенное перемещение выходит за пределы.",
    "The printer did not answer in time.": "Принтер не ответил вовремя.",
    "Cannot reach the printer.": "Не удаётся связаться с принтером.",
}


def main():
    global LANG
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    st = QSettings("k1c-monitor", "k1c-monitor")
    LANG = st.value("lang") or "en"
    apply_theme(app, st.value("theme", "system"))
    w = MainWindow()
    w.show()
    import signal                                   # Ctrl+C in the terminal closes the window cleanly
    signal.signal(signal.SIGINT, lambda *_: w.close())
    wake = QTimer()                                 # lets Python notice the signal while Qt runs its event loop
    wake.timeout.connect(lambda: None)
    wake.start(250)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()