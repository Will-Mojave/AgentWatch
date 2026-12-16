# -*- coding: utf-8 -*-
"""
AgentWatch — 桌面悬浮监控条
实时显示 WorkBuddy / ChatGPT / Grok Bot / Cursor 的工作状态，
智能体任务完成时在屏幕右下角弹出完成通知卡片。

运行：py agentwatch.py        （无控制台：pyw agentwatch.py）
打包：py -m PyInstaller --onefile --noconsole --name AgentWatch --icon agentwatch.ico agentwatch.py
依赖：标准库 + tkinter；托盘图标用 pystray + Pillow（缺失时自动降级为无托盘）。
"""
import ctypes
import ctypes.wintypes as wt
import json
import math
import os
import queue
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont

FROZEN = bool(getattr(sys, "frozen", False))
HERE = os.path.dirname(os.path.abspath(__file__))
if not FROZEN and HERE not in sys.path:
    sys.path.insert(0, HERE)
import providers as P  # noqa: E402

# 打包成 exe 后，配置写在 exe 同目录；源码运行时写在脚本目录
APP_DIR = os.path.dirname(os.path.abspath(sys.executable)) if FROZEN else HERE
CONFIG_PATH = os.path.join(APP_DIR, "config.json")
APP_NAME = "AgentWatch"

# --------------------------------------------------------------------------
# 视觉常量
# --------------------------------------------------------------------------
TRANSPARENT = "#010203"

C_CARD = "#141A26"
C_CARD_BORDER = "#2A3549"
C_SEP = "#202A3B"
C_TITLE = "#E7EDF9"
C_NAME = "#E4EAF6"
C_NAME_DIM = "#7F8BA0"
C_STATUS_DIM = "#7C889D"
C_DETAIL = "#7E8BA1"
C_WORK = "#66B6FF"
C_HALO = "#27405F"
C_IDLE_DOT = "#3ECF8E"
C_DONE = "#54DDA8"
C_OFF_DOT = "#3E4859"
C_OFF_TXT = "#576276"
C_LIVE = "#8FA0BA"

C_TOAST_BG = "#1A2233"
C_TOAST_BORDER = "#3A4A66"
C_TOAST_TITLE = "#F3F6FC"
C_TOAST_SUB = "#8E9CB4"
C_TOAST_BODY = "#C9D4E6"

# 像素基准尺寸（96 DPI）
PANEL_W, PANEL_H = 328, 250
HEADER_H = 42
ROW_H = 50
PILL_W, PILL_H = 158, 36
TOAST_W = 384

POLL_MS = 450
TICK_MS = 80


def fmt_dur(x):
    x = int(max(0, round(x)))
    h, m, s = x // 3600, (x % 3600) // 60, x % 60
    if h:
        return "%d:%02d:%02d" % (h, m, s)
    return "%02d:%02d" % (m, s)


def elide(text, font, maxw):
    if not text:
        return ""
    if font.measure(text) <= maxw:
        return text
    ell = "…"
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if font.measure(text[:mid] + ell) <= maxw:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + ell


def wrap_lines(text, font, maxw, max_lines=2):
    if not text:
        return [""]
    lines, i, n = [], 0, len(text)
    while i < n and len(lines) < max_lines:
        cur = ""
        last = (len(lines) == max_lines - 1)
        while i < n:
            ch = text[i]
            test = cur + ch
            if font.measure(test + ("…" if last else "")) > maxw and cur:
                break
            cur = test
            i += 1
        if last and i < n:
            lines.append(cur.rstrip() + "…")
            break
        lines.append(cur)
    return lines


# --------------------------------------------------------------------------
# Win32 辅助
# --------------------------------------------------------------------------
user32 = ctypes.windll.user32


def set_dpi_aware():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


def get_dpi_scale():
    try:
        dpi = user32.GetDpiForSystem()
        if dpi:
            return dpi / 96.0
    except Exception:
        pass
    return 1.0


def work_area():
    """主屏工作区（排除任务栏），返回 (l, t, r, b)。"""
    r = wt.RECT()
    SPI_GETWORKAREA = 0x0030
    try:
        if user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(r), 0):
            return r.left, r.top, r.right, r.bottom
    except Exception:
        pass
    return 0, 0, user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)


def pids_for(proc, names):
    pids = []
    for n in names:
        info = proc.get(n)
        if info:
            pids.extend(info["pids"])
    return pids


def focus_window(pids):
    if not pids:
        return False
    want = set(pids)
    found = []

    def cb(hwnd, lparam):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            pid = wt.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value in want and user32.GetWindowTextLengthW(hwnd) > 0:
                found.append(hwnd)
        except Exception:
            pass
        return True

    try:
        user32.EnumWindows(WNDENUMPROC(cb), 0)
    except Exception:
        return False
    if not found:
        return False
    h = found[0]
    try:
        user32.ShowWindow(h, 9)  # SW_RESTORE
        user32.SetForegroundWindow(h)
        return True
    except Exception:
        return False


# --------------------------------------------------------------------------
# 配置
# --------------------------------------------------------------------------
DEFAULT_CFG = {
    "x": None,
    "y": None,
    "collapsed": False,
    "sound": True,
    "toast_secs": 7.0,
}


def load_cfg():
    cfg = dict(DEFAULT_CFG)
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            cfg.update({k: data[k] for k in DEFAULT_CFG if k in data})
    except Exception:
        pass
    return cfg


def save_cfg(cfg):
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def autostart_path():
    appdata = os.environ.get("APPDATA", "")
    return os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs", "Startup", "AgentWatch.vbs")


def autostart_enabled():
    return os.path.exists(autostart_path())


def set_autostart(enable):
    p = autostart_path()
    try:
        if enable:
            if FROZEN:
                cmd = '"%s"' % os.path.abspath(sys.executable)
            else:
                pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
                if not os.path.exists(pyw):
                    pyw = sys.executable
                cmd = '"%s" "%s"' % (pyw, os.path.abspath(__file__))
            content = (
                'Set sh = CreateObject("WScript.Shell")\r\n'
                'sh.Run "%s", 0, False\r\n' % cmd.replace('"', '""')
            )
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-16") as f:
                f.write(content)
        elif os.path.exists(p):
            os.remove(p)
    except Exception:
        pass


def make_icon_image(size=64):
    """程序化绘制托盘/窗口图标：深色圆角方块 + 蓝色雷达环 + 绿点。"""
    from PIL import Image, ImageDraw
    k = size / 64.0
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # 背景圆角方块
    d.rounded_rectangle([1 * k, 1 * k, 63 * k, 63 * k], radius=14 * k,
                        fill=(20, 26, 38, 255), outline=(58, 74, 102, 255), width=max(1, int(2 * k)))
    # 外环
    d.ellipse([14 * k, 14 * k, 50 * k, 50 * k], outline=(102, 182, 255, 255), width=max(2, int(4 * k)))
    # 中心点
    d.ellipse([25 * k, 25 * k, 39 * k, 39 * k], fill=(102, 182, 255, 255))
    # 右下完成点
    d.ellipse([40 * k, 40 * k, 56 * k, 56 * k], fill=(62, 207, 142, 255), outline=(20, 26, 38, 255),
              width=max(1, int(2 * k)))
    return img


def _log_tray_error(exc):
    try:
        with open(os.path.join(APP_DIR, "tray_error.log"), "w", encoding="utf-8") as f:
            f.write("%s: %s" % (type(exc).__name__, exc))
    except Exception:
        pass


def single_instance_guard():
    """命名互斥量防多开；已有实例时返回 None。"""
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW.restype = wt.HANDLE
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR]
        h = kernel32.CreateMutexW(None, False, "Local\\%s_SingleInstance" % APP_NAME)
        if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            return None
        return h
    except Exception:
        return True


def play_sound():
    try:
        import winsound
        winsound.MessageBeep(winsound.MB_OK)
    except Exception:
        pass


# --------------------------------------------------------------------------
# 主应用
# --------------------------------------------------------------------------
class AgentWatchApp:
    def __init__(self):
        self.cfg = load_cfg()
        self.scale = get_dpi_scale()
        self.providers = P.build_providers()
        self.sampler = P.ProcSampler()
        self.proc = {}
        self.states = [p.out() for p in self.providers]
        self.toast_queue = []
        self.toast_active = None
        self._toast_alpha = 0.0
        self._tick_count = 0
        self._ui_queue = queue.Queue()
        self._tray = None
        self._tray_title = None
        self._visible = True

        self.root = tk.Tk()
        self.root.title("AgentWatch")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg=TRANSPARENT)
        try:
            self.root.attributes("-transparentcolor", TRANSPARENT)
        except Exception:
            pass
        self.root.resizable(False, False)

        self._init_fonts()
        self.collapsed = bool(self.cfg.get("collapsed"))
        self._build_panel()
        self._build_toast()
        self._bind_events()
        self._apply_layout_initial()

        self._last_poll = 0.0
        self._start_tray()
        self.root.after(150, self._poll)
        self.root.after(TICK_MS, self._tick)

    # ---- 尺寸/字体 ----
    def S(self, v):
        return int(round(v * self.scale))

    def _init_fonts(self):
        s = self.scale
        self.f_title = tkfont.Font(family="Segoe UI", size=-int(12 * s), weight="bold")
        self.f_small = tkfont.Font(family="Microsoft YaHei UI", size=-int(10 * s))
        self.f_app = tkfont.Font(family="Microsoft YaHei UI", size=-int(13 * s), weight="bold")
        self.f_status = tkfont.Font(family="Microsoft YaHei UI", size=-int(11 * s))
        self.f_detail = tkfont.Font(family="Microsoft YaHei UI", size=-int(10 * s))
        self.f_t_title = tkfont.Font(family="Microsoft YaHei UI", size=-int(14 * s), weight="bold")
        self.f_t_meta = tkfont.Font(family="Microsoft YaHei UI", size=-int(10 * s))
        self.f_t_body = tkfont.Font(family="Microsoft YaHei UI", size=-int(11 * s))

    # ---- 面板绘制 ----
    def _build_panel(self):
        W, H = self.S(PANEL_W), self.S(PANEL_H)
        self.panel = tk.Canvas(self.root, width=W, height=H, bg=TRANSPARENT,
                               highlightthickness=0, bd=0)
        self.panel.pack()

        # 迷你模式画布（折叠时显示）
        self.pill = tk.Canvas(self.root, width=self.S(PILL_W), height=self.S(PILL_H), bg=TRANSPARENT,
                              highlightthickness=0, bd=0)

        p = self.panel
        # 卡片背景 + 细边
        self.card_id = self._round_rect(p, 1, 1, W - 1, H - 1, self.S(16), fill=C_CARD, outline=C_CARD_BORDER, width=1)

        # 标题
        p.create_text(self.S(18), self.S(21), text="AGENT WATCH", anchor="w", font=self.f_title, fill=C_TITLE)
        self.live_dot = p.create_oval(0, 0, 0, 0, fill=C_LIVE, outline="")
        self.live_txt = p.create_text(0, 0, text="", anchor="w", font=self.f_small, fill=C_LIVE)
        self.collapse_txt = p.create_text(W - self.S(36), self.S(21), text="—", anchor="e",
                                          font=self.f_status, fill="#6F7C93", tags=("hdrbtn",))
        self.close_txt = p.create_text(W - self.S(15), self.S(20), text="✕", anchor="e",
                                       font=self.f_status, fill="#6F7C93", tags=("hdrbtn",))
        # 标题下的分隔线
        p.create_line(self.S(14), self.S(HEADER_H - 2), W - self.S(14), self.S(HEADER_H - 2), fill=C_SEP)

        # 4 行
        self.rows = []
        y0 = self.S(HEADER_H)
        rh = self.S(ROW_H)
        for i, prov in enumerate(self.providers):
            ry = y0 + i * rh
            cy = ry + self.S(17)
            halo = p.create_oval(0, 0, 0, 0, fill=C_HALO, outline="")
            dot = p.create_oval(0, 0, 0, 0, fill=C_OFF_DOT, outline="")
            name = p.create_text(self.S(46), cy, text=prov.name, anchor="w", font=self.f_app, fill=C_NAME)
            status = p.create_text(W - self.S(18), cy, text="", anchor="e", font=self.f_status, fill=C_STATUS_DIM)
            detail = p.create_text(self.S(46), ry + self.S(35), text="", anchor="w", font=self.f_detail, fill=C_DETAIL)
            if i < len(self.providers) - 1:
                p.create_line(self.S(16), ry + rh - 1, W - self.S(16), ry + rh - 1, fill=C_SEP)
            self.rows.append({"prov": prov, "halo": halo, "dot": dot, "name": name, "status": status, "detail": detail})

        # 迷你模式
        q = self.pill
        self.pill_card = self._round_rect(q, 1, 1, self.S(PILL_W) - 1, self.S(PILL_H) - 1, self.S(14),
                                          fill=C_CARD, outline=C_CARD_BORDER, width=1)
        self.pill_dot = q.create_oval(0, 0, 0, 0, fill=C_IDLE_DOT, outline="")
        self.pill_txt = q.create_text(0, 0, text="AGENT WATCH", anchor="w", font=self.f_status, fill=C_NAME)

    def _round_rect(self, c, x1, y1, x2, y2, r, **kw):
        # 用四段圆弧的离散点拼出精确圆角矩形（Tk 的 smooth 多边形会让边鼓包）
        r = min(r, (x2 - x1) / 2.0, (y2 - y1) / 2.0)
        steps = 10
        pts = []
        corners = ((x2 - r, y1 + r, -90), (x2 - r, y2 - r, 0), (x1 + r, y2 - r, 90), (x1 + r, y1 + r, 180))
        for cx, cy, a0 in corners:
            for i in range(steps + 1):
                a = math.radians(a0 + 90.0 * i / steps)
                pts.extend([cx + r * math.cos(a), cy + r * math.sin(a)])
        return c.create_polygon(pts, smooth=False, **kw)

    # ---- Toast ----
    def _build_toast(self):
        W, H = self.S(TOAST_W), self.S(100)
        self.toast_w, self.toast_h = W, H
        self.toast = tk.Toplevel(self.root)
        self.toast.overrideredirect(True)
        self.toast.attributes("-topmost", True)
        self.toast.configure(bg=TRANSPARENT)
        try:
            self.toast.attributes("-transparentcolor", TRANSPARENT)
        except Exception:
            pass
        self.toast.withdraw()
        c = tk.Canvas(self.toast, width=W, height=H, bg=TRANSPARENT, highlightthickness=0, bd=0)
        c.pack()
        self.toast_canvas = c
        self._round_rect(c, 1, 1, W - 1, H - 1, self.S(14), fill=C_TOAST_BG, outline=C_TOAST_BORDER, width=1)
        # 左侧强调色条
        self.t_bar = c.create_rectangle(self.S(10), self.S(14), self.S(13), H - self.S(14), fill=C_WORK, outline="")
        self.t_dot = c.create_oval(0, 0, 0, 0, fill=C_WORK, outline="")
        self.t_title = c.create_text(0, 0, text="", anchor="w", font=self.f_t_title, fill=C_TOAST_TITLE)
        self.t_time = c.create_text(W - self.S(16), 0, text="", anchor="e", font=self.f_t_meta, fill=C_TOAST_SUB)
        self.t_meta = c.create_text(0, 0, text="", anchor="w", font=self.f_t_meta, fill=C_TOAST_SUB)
        self.t_line1 = c.create_text(0, 0, text="", anchor="w", font=self.f_t_body, fill=C_TOAST_BODY)
        self.t_line2 = c.create_text(0, 0, text="", anchor="w", font=self.f_t_body, fill=C_TOAST_BODY)

    def _toast_geometry(self, offset_px, alpha):
        wa_l, wa_t, wa_r, wa_b = work_area()
        x = wa_r - self.toast_w - self.S(16) + offset_px
        y = wa_b - self.toast_h - self.S(16)
        self.toast.geometry("+%d+%d" % (int(x), int(y)))
        try:
            self.toast.attributes("-alpha", max(0.05, min(1.0, alpha)))
        except Exception:
            pass

    def _show_next_toast(self):
        if self.toast_active or not self.toast_queue:
            return
        ev = self.toast_queue.pop(0)
        self.toast_active = {"ev": ev, "phase": "in", "t": time.time()}
        c = self.toast_canvas
        S = self.S
        accent = ev.get("accent") or C_WORK
        c.itemconfigure(self.t_bar, fill=accent)
        c.coords(self.t_dot, S(22), S(25), S(22) + S(8), S(25) + S(8))
        c.itemconfigure(self.t_dot, fill=accent)
        c.coords(self.t_title, S(38), S(25))
        c.itemconfigure(self.t_title, text="%s · 任务完成" % ev.get("app", ""))
        c.coords(self.t_time, self.toast_w - S(16), S(25))
        c.itemconfigure(self.t_time, text=time.strftime("%H:%M:%S", time.localtime(ev.get("at", time.time()))))
        meta = "点击定位到应用"
        if ev.get("duration") is not None:
            meta = "耗时 %s  ·  %s" % (fmt_dur(ev["duration"]), meta)
        c.coords(self.t_meta, S(18), S(45))
        c.itemconfigure(self.t_meta, text=meta)
        lines = wrap_lines(ev.get("summary") or "任务已结束", self.f_t_body, self.toast_w - S(36), 2)
        c.coords(self.t_line1, S(18), S(65))
        c.itemconfigure(self.t_line1, text=lines[0] if lines else "")
        c.coords(self.t_line2, S(18), S(82))
        c.itemconfigure(self.t_line2, text=lines[1] if len(lines) > 1 else "")
        self._toast_alpha = 0.05
        self.toast.deiconify()
        self.toast.lift()
        self._toast_geometry(self.S(26), 0.05)
        self.toast.after(16, self._toast_anim)

    def _toast_anim(self):
        a = self.toast_active
        if not a:
            return
        now = time.time()
        if a["phase"] == "in":
            p = min(1.0, (now - a["t"]) / 0.16)
            ease = 1 - (1 - p) ** 3
            self._toast_alpha = 0.05 + 0.95 * ease
            self._toast_geometry(int(self.S(26) * (1 - ease)), self._toast_alpha)
            if p >= 1.0:
                a["phase"] = "show"
                a["t"] = now
                self.toast.after(40, self._toast_anim)
            else:
                self.toast.after(16, self._toast_anim)
        elif a["phase"] == "show":
            secs = float(self.cfg.get("toast_secs") or 7.0)
            if now - a["t"] >= secs:
                a["phase"] = "out"
                a["t"] = now
                self.toast.after(16, self._toast_anim)
            else:
                self.toast.after(120, self._toast_anim)
        elif a["phase"] == "out":
            p = min(1.0, (now - a["t"]) / 0.28)
            self._toast_geometry(int(self.S(18) * p), 1.0 - p * 0.95)
            if p >= 1.0:
                self.toast.withdraw()
                self.toast_active = None
                self.toast.after(60, self._show_next_toast)
            else:
                self.toast.after(16, self._toast_anim)

    def _dismiss_toast(self, focus=True):
        a = self.toast_active
        if not a:
            return
        if focus:
            self._focus_by_key(a["ev"].get("key"))
        self.toast_active = None
        self.toast.withdraw()

    # ---- 事件绑定 ----
    def _bind_events(self):
        for canvas in (self.panel, self.pill):
            canvas.bind("<Button-1>", self._on_press)
            canvas.bind("<B1-Motion>", self._on_drag)
            canvas.bind("<ButtonRelease-1>", self._on_release)
            canvas.bind("<Button-3>", self._on_menu)
            canvas.bind("<Double-Button-1>", self._on_double)
        self.panel.bind("<Motion>", self._on_motion)
        self.panel.bind("<Leave>", self._on_leave)
        self.toast_canvas.bind("<Button-1>", lambda e: self._dismiss_toast(True))
        self._menu = tk.Menu(self.root, tearoff=0, font=self.f_small)
        self.var_sound = tk.BooleanVar(value=bool(self.cfg.get("sound")))
        self.var_auto = tk.BooleanVar(value=autostart_enabled())

    def _apply_layout_initial(self):
        wa_l, wa_t, wa_r, wa_b = work_area()
        if self.collapsed:
            self._show_collapsed()
        else:
            self._show_expanded()
        w = self.S(PILL_W) if self.collapsed else self.S(PANEL_W)
        x, y = self.cfg.get("x"), self.cfg.get("y")
        if x is None or y is None or not self._on_screen(x, y):
            x = wa_r - w - self.S(20)
            y = wa_t + self.S(48)
        self._place(x, y)
        self._place_w = w

    def _on_screen(self, x, y):
        return (0 <= x < user32.GetSystemMetrics(0) - 60) and (0 <= y < user32.GetSystemMetrics(1) - 40)

    def _place(self, x, y):
        self.root.geometry("+%d+%d" % (int(x), int(y)))
        self.pos_x, self.pos_y = int(x), int(y)

    def _show_expanded(self):
        self.pill.pack_forget()
        self.panel.pack()
        self.root.geometry("%dx%d" % (self.S(PANEL_W), self.S(PANEL_H)))
        self.collapsed = False

    def _show_collapsed(self):
        self.panel.pack_forget()
        self.pill.pack()
        self.root.geometry("%dx%d" % (self.S(PILL_W), self.S(PILL_H)))
        self.collapsed = True

    def _toggle_collapse(self):
        wa_l, wa_t, wa_r, wa_b = work_area()
        right = self.pos_x + (self.S(PILL_W) if self.collapsed else self.S(PANEL_W))
        self.cfg["collapsed"] = not self.collapsed
        if self.collapsed:
            self._show_expanded()
        else:
            self._show_collapsed()
        w = self.S(PILL_W) if self.collapsed else self.S(PANEL_W)
        x = max(0, min(wa_r - w, right - w))
        self._place(x, self.pos_y)
        self._save_cfg()

    def _save_cfg(self):
        self.cfg["x"] = self.pos_x
        self.cfg["y"] = self.pos_y
        self.cfg["collapsed"] = self.collapsed
        self.cfg["sound"] = bool(self.var_sound.get())
        save_cfg(self.cfg)

    # ---- 鼠标 ----
    def _on_press(self, e):
        self._press = (e.x_root, e.y_root, self.pos_x, self.pos_y, e.x, e.y)
        self._dragged = False

    def _on_drag(self, e):
        px, py, wx, wy, ex, ey = self._press
        dx, dy = e.x_root - px, e.y_root - py
        if abs(dx) + abs(dy) > 4:
            self._dragged = True
        if self._dragged:
            nx, ny = wx + dx, wy + dy
            # 至少保留一部分在屏幕内
            sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
            nx = max(-self.root.winfo_width() + 60, min(sw - 60, nx))
            ny = max(0, min(sh - 40, ny))
            self._place(nx, ny)

    def _on_release(self, e):
        if self._dragged:
            self._save_cfg()
            self._press = None
            return
        self._press = None
        if self.collapsed:
            self._toggle_collapse()
            return
        # 命中标题栏按钮？
        W = self.S(PANEL_W)
        if e.y <= self.S(HEADER_H) and e.x >= W - self.S(58):
            if e.x >= W - self.S(30):
                self._hide_to_tray()       # ✕ -> 缩到右下角托盘
            else:
                self._toggle_collapse()    # — -> 迷你胶囊
            return
        # 命中某一行 -> 聚焦该应用
        idx = int((e.y - self.S(HEADER_H)) // self.S(ROW_H))
        if 0 <= idx < len(self.providers):
            self._focus_by_key(self.providers[idx].key)

    def _on_motion(self, e):
        if getattr(self, "_dragged", False):
            return
        W = self.S(PANEL_W)
        in_hdr = e.y <= self.S(HEADER_H)
        over_close = in_hdr and e.x >= W - self.S(30)
        over_col = in_hdr and W - self.S(58) <= e.x < W - self.S(30)
        self.panel.itemconfigure(self.close_txt, fill="#FF8080" if over_close else "#6F7C93")
        self.panel.itemconfigure(self.collapse_txt, fill="#D5DEEC" if over_col else "#6F7C93")
        self.root.config(cursor="hand2" if (over_close or over_col) else "")

    def _on_leave(self, e):
        self.panel.itemconfigure(self.close_txt, fill="#6F7C93")
        self.panel.itemconfigure(self.collapse_txt, fill="#6F7C93")
        self.root.config(cursor="")

    def _on_double(self, e):
        pass

    def _focus_by_key(self, key):
        for prov in self.providers:
            if prov.key == key:
                pids = pids_for(self.proc, prov.proc_names)
                focus_window(pids)
                return

    def _on_menu(self, e):
        self.var_auto.set(autostart_enabled())
        m = self._menu
        m.delete(0, "end")
        m.add_checkbutton(label="任务完成提示音", variable=self.var_sound, command=self._on_sound_toggle)
        m.add_checkbutton(label="开机自动启动", variable=self.var_auto, command=self._on_auto_toggle)
        m.add_separator()
        m.add_command(label="展开面板" if self.collapsed else "收起为迷你条", command=self._toggle_collapse)
        m.add_command(label="隐藏到托盘（右下角）", command=self._hide_to_tray)
        m.add_command(label="回到默认位置", command=self._reset_pos)
        m.add_separator()
        m.add_command(label="退出 AgentWatch", command=self._quit)
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            m.grab_release()

    def _on_sound_toggle(self):
        self.cfg["sound"] = bool(self.var_sound.get())
        self._save_cfg()

    def _on_auto_toggle(self):
        set_autostart(bool(self.var_auto.get()))
        self.var_auto.set(autostart_enabled())

    def _reset_pos(self):
        wa_l, wa_t, wa_r, wa_b = work_area()
        w = self.S(PILL_W) if self.collapsed else self.S(PANEL_W)
        self._place(wa_r - w - self.S(20), wa_t + self.S(48))
        self._save_cfg()

    # ---- 托盘（右下角通知区域） ----
    def _start_tray(self):
        try:
            import pystray
            image = make_icon_image(64)
            menu = pystray.Menu(
                pystray.MenuItem(lambda item: "隐藏面板" if self._visible else "显示面板",
                                 lambda icon, item: self._ui_queue.put("toggle_visible"), default=True),
                pystray.MenuItem("迷你条模式", lambda icon, item: self._ui_queue.put("collapse")),
                pystray.MenuItem("任务完成提示音", lambda icon, item: self._ui_queue.put("toggle_sound"),
                                 checked=lambda item: bool(self.cfg.get("sound", True))),
                pystray.MenuItem("开机自动启动", lambda icon, item: self._ui_queue.put("toggle_auto"),
                                 checked=lambda item: autostart_enabled()),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("退出 AgentWatch", lambda icon, item: self._ui_queue.put("quit")),
            )
            self._tray = pystray.Icon(APP_NAME, image, "AgentWatch · 监控中", menu)

            def _tray_thread():
                try:
                    self._tray.run()
                except Exception as exc:  # 托盘线程异常：记录到日志，面板功能不受影响
                    _log_tray_error(exc)

            threading.Thread(target=_tray_thread, daemon=True, name="AgentWatchTray").start()
        except Exception as exc:
            self._tray = None
            _log_tray_error(exc)

    def _set_visible(self, visible):
        if visible == self._visible:
            return
        self._visible = visible
        try:
            if visible:
                self.root.deiconify()
                self.root.lift()
                self.root.attributes("-topmost", True)
            else:
                self.root.withdraw()
        except Exception:
            pass

    def _hide_to_tray(self):
        self._save_cfg()
        self._set_visible(False)

    def _process_ui_queue(self):
        while True:
            try:
                action = self._ui_queue.get_nowait()
            except queue.Empty:
                break
            try:
                if action == "toggle_visible":
                    self._set_visible(not self._visible)
                elif action == "collapse":
                    self._set_visible(True)
                    self._toggle_collapse()
                elif action == "toggle_sound":
                    self.var_sound.set(not bool(self.cfg.get("sound", True)))
                    self._on_sound_toggle()
                elif action == "toggle_auto":
                    self.var_auto.set(not autostart_enabled())
                    self._on_auto_toggle()
                elif action == "quit":
                    self._quit()
                    return
            except Exception:
                pass

    def _update_tray_title(self, working_n):
        if self._tray is None:
            return
        title = "AgentWatch · %d 个执行中" % working_n if working_n else "AgentWatch · 空闲"
        if title != self._tray_title:
            self._tray_title = title
            try:
                self._tray.title = title
            except Exception:
                pass

    def _quit(self):
        self._quitted = True
        self._save_cfg()
        if self._tray is not None:
            try:
                self._tray.stop()
            except Exception:
                pass
            self._tray = None
        try:
            self.root.destroy()
        except Exception:
            pass

    # ---- 轮询 ----
    def _poll(self):
        try:
            now = time.time()
            self.proc = self.sampler.sample(now)
            for prov in self.providers:
                try:
                    st, events = prov.poll(now, self.proc)
                except Exception as ex:  # 单个 provider 出错不影响其它
                    st = prov.out()
                    events = []
                    st["note"] = "读取失败: %s" % str(ex)[:30]
                if events:
                    for ev in events:
                        self.toast_queue.append(ev)
                    if self.cfg.get("sound", True):
                        play_sound()
            self.states = [p.out() for p in self.providers]
            self.refresh_panel(now)
            if self.toast_queue and not self.toast_active:
                self._show_next_toast()
        except Exception:
            pass
        self.root.after(POLL_MS, self._poll)

    # ---- 渲染 ----
    def refresh_panel(self, now=None):
        now = now or time.time()
        p = self.panel
        S = self.S
        working_n = 0
        for row in self.rows:
            st = row["prov"].out()
            state = st["state"]
            label = st["name"]
            if state == "working":
                working_n += 1
                dur = now - (st["since"] or now)
                s_txt = ("执行中 " + fmt_dur(dur)) if dur >= 1 else "执行中"
                s_col = C_WORK
                n_col = C_NAME
                if st["note"]:
                    d_txt = st["note"]
                elif st["summary"]:
                    d_txt = "最近：" + st["summary"]
                else:
                    d_txt = "正在处理任务…"
                dot_col = C_WORK
            elif state == "done":
                s_txt = "✓ 完成 " + time.strftime("%H:%M", time.localtime(st["done_at"] or now))
                s_col = C_DONE
                n_col = C_NAME
                d_txt = st["summary"] or "任务完成"
                dot_col = C_IDLE_DOT
            elif state == "idle":
                s_txt = "空闲" if not st["note"] else st["note"]
                s_col = C_STATUS_DIM
                n_col = "#C3CCDC"
                d_txt = ("最近：" + st["summary"]) if st["summary"] else "没有进行中的任务"
                dot_col = C_IDLE_DOT
            else:
                s_txt = "未运行"
                s_col = C_OFF_TXT
                n_col = C_NAME_DIM
                d_txt = "启动后自动出现"
                dot_col = C_OFF_DOT

            p.itemconfigure(row["name"], text=label, fill=n_col)
            p.itemconfigure(row["status"], text=s_txt, fill=s_col)
            p.itemconfigure(row["detail"], text=elide(d_txt, self.f_detail, S(PANEL_W) - S(46) - S(18)),
                            fill=C_DETAIL if state != "off" else "#4E596C")
            p.itemconfigure(row["dot"], fill=dot_col)
            # 位置
            ry = S(HEADER_H) + self.rows.index(row) * S(ROW_H)
            cy = ry + S(17)
            row["cy"] = cy
        # 右上角摘要文字
        if working_n:
            p.itemconfigure(self.live_txt, text="%d 个执行中" % working_n, fill=C_WORK)
        else:
            p.itemconfigure(self.live_txt, text="监控中", fill=C_LIVE)
        lw = self.f_small.measure(p.itemcget(self.live_txt, "text"))
        p.coords(self.live_txt, S(PANEL_W) - S(60) - lw, S(21))
        p.coords(self.live_dot, S(PANEL_W) - S(60) - lw - S(12), S(21) - S(4),
                 S(PANEL_W) - S(60) - lw - S(4), S(21) + S(4))
        self._update_tray_title(working_n)

        # 迷你条
        q = self.pill
        if working_n:
            pill_txt = "%d 个执行中" % working_n
            pill_col = C_WORK
        else:
            pill_txt = "AGENT WATCH · 空闲"
            pill_col = C_LIVE
        q.itemconfigure(self.pill_txt, text=pill_txt, fill=pill_col)
        tw = self.f_status.measure(pill_txt)
        q.coords(self.pill_txt, S(32), S(PILL_H // 2))
        q.coords(self.pill_dot, S(16), S(PILL_H // 2) - S(4), S(24), S(PILL_H // 2) + S(4))
        q.itemconfigure(self.pill_dot, fill=C_WORK if working_n else C_IDLE_DOT)

    def _tick(self):
        """高频动画：执行中行的呼吸光环 + 处理托盘菜单事件。"""
        self._tick_count += 1
        self._process_ui_queue()
        if getattr(self, "_quitted", False):
            return
        if not self._visible:
            self.root.after(TICK_MS, self._tick)
            return
        now = time.time()
        p = self.panel
        S = self.S
        phase = (now * 2.6) % (2 * math.pi)
        for row in self.rows:
            prov = row["prov"]
            if prov.state == "working":
                cy = row.get("cy", S(HEADER_H) + S(17))
                pulse = (math.sin(phase) + 1) / 2
                r = S(9 + 3 * pulse)
                cx = S(28)
                p.coords(row["halo"], cx - r, cy - r, cx + r, cy + r)
                p.itemconfigure(row["halo"], state="normal", fill=C_HALO)
                dd = S(4.5)
                p.coords(row["dot"], cx - dd, cy - dd, cx + dd, cy + dd)
            else:
                p.itemconfigure(row["halo"], state="hidden")
                if row.get("cy") is not None:
                    cy = row["cy"]
                    cx = S(28)
                    dd = S(4.5 if prov.state in ("idle", "done") else 4)
                    p.coords(row["dot"], cx - dd, cy - dd, cx + dd, cy + dd)
        self.root.after(TICK_MS, self._tick)

    def run(self):
        self.root.mainloop()


def main():
    guard = single_instance_guard()
    if guard is None:
        return
    set_dpi_aware()
    app = AgentWatchApp()
    app.run()


if __name__ == "__main__":
    main()
