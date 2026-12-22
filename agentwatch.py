# -*- coding: utf-8 -*-
"""
AgentWatch — 桌面悬浮监控条
实时显示 WorkBuddy / ChatGPT / Grok Bot / Antigravity / Gemini / Cursor 的工作状态，
智能体任务完成时在屏幕右下角弹出完成通知卡片。

运行：py agentwatch.py        （无控制台：pyw agentwatch.py）
打包：py -m PyInstaller --onefile --noconsole --name AgentWatch --icon agentwatch.ico agentwatch.py
依赖：标准库 + tkinter；托盘图标用 pystray + Pillow（缺失时自动降级为无托盘）。
"""
import ctypes
import ctypes.wintypes as wt
import glob
import json
import math
import os
import queue
import subprocess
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

# 像素基准尺寸（96 DPI）；面板高度 = 标题栏 42 + 每个被监控应用一行 50 + 底部留白 8
PANEL_W, PANEL_H = 328, 42 + 50 * 6 + 8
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
        ctypes.windll.shcore.SetProcessDpiAwareness(2)   # PER_MONITOR_DPI_AWARE
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", _RECT), ("rcWork", _RECT), ("dwFlags", wt.DWORD)]


try:
    user32.MonitorFromPoint.argtypes = [_POINT, wt.DWORD]
    user32.MonitorFromPoint.restype = wt.HMONITOR
    user32.GetMonitorInfoW.argtypes = [wt.HMONITOR, ctypes.c_void_p]
    user32.GetMonitorInfoW.restype = wt.BOOL
except Exception:
    pass

try:
    _shcore = ctypes.windll.shcore
    _shcore.GetDpiForMonitor.argtypes = [wt.HMONITOR, ctypes.c_int,
                                         ctypes.POINTER(wt.UINT), ctypes.POINTER(wt.UINT)]
    _shcore.GetDpiForMonitor.restype = ctypes.c_long
except Exception:
    _shcore = None


def get_dpi_scale():
    """主屏（系统）DPI 缩放，作为兜底。"""
    try:
        dpi = user32.GetDpiForSystem()
        if dpi:
            return dpi / 96.0
    except Exception:
        pass
    return 1.0


def monitor_from_point(x, y, nearest=True):
    """返回坐标所在（或最近）的显示器句柄；不在任何显示器上时返回 None。"""
    try:
        return user32.MonitorFromPoint(_POINT(int(x), int(y)), 2 if nearest else 0) or None
    except Exception:
        return None


def monitor_work(hmon):
    """某个显示器的可用工作区（排除任务栏）：(l, t, r, b)。"""
    if not hmon:
        return None
    try:
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            r = mi.rcWork
            return r.left, r.top, r.right, r.bottom
    except Exception:
        pass
    return None


def work_rect_at(x, y):
    """离 (x, y) 最近的显示器的工作区；失败时退回主屏工作区。"""
    wr = monitor_work(monitor_from_point(x, y, nearest=True))
    if wr:
        return wr
    wa_l, wa_t, wa_r, wa_b = work_area()
    return wa_l, wa_t, wa_r, wa_b


def dpi_scale_at(x, y, fallback=None):
    """(x, y) 所在显示器的 DPI 缩放（每显示器 DPI）。"""
    h = monitor_from_point(x, y, nearest=True)
    if h and _shcore is not None:
        try:
            dx, dy = wt.UINT(), wt.UINT()
            if _shcore.GetDpiForMonitor(h, 0, ctypes.byref(dx), ctypes.byref(dy)) == 0 and dx.value:
                return dx.value / 96.0
        except Exception:
            pass
    return fallback if fallback is not None else get_dpi_scale()


def work_area():
    """主屏工作区（排除任务栏），返回 (l, t, r, b)。"""
    r = _RECT()
    SPI_GETWORKAREA = 0x0030
    try:
        if user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(r), 0):
            return r.left, r.top, r.right, r.bottom
    except Exception:
        pass
    return 0, 0, user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

GW_OWNER = 4
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
SW_SHOW = 5
SW_RESTORE = 9
SW_MAXIMIZE = 3

try:
    user32.EnumWindows.argtypes = [WNDENUMPROC, wt.LPARAM]
    user32.EnumWindows.restype = wt.BOOL
    user32.IsWindowVisible.argtypes = [wt.HWND]
    user32.IsWindowVisible.restype = wt.BOOL
    user32.IsIconic.argtypes = [wt.HWND]
    user32.IsIconic.restype = wt.BOOL
    user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    user32.GetWindowThreadProcessId.restype = wt.DWORD
    user32.GetWindow.argtypes = [wt.HWND, wt.UINT]
    user32.GetWindow.restype = wt.HWND
    user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(_RECT)]
    user32.GetWindowRect.restype = wt.BOOL
    user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
    user32.GetWindowLongW.restype = ctypes.c_long
    user32.GetClassNameW.argtypes = [wt.HWND, ctypes.POINTER(ctypes.c_wchar), ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    user32.GetWindowTextLengthW.argtypes = [wt.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wt.HWND, ctypes.POINTER(ctypes.c_wchar), ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wt.BOOL
    user32.SetForegroundWindow.argtypes = [wt.HWND]
    user32.SetForegroundWindow.restype = wt.BOOL
    user32.BringWindowToTop.argtypes = [wt.HWND]
    user32.BringWindowToTop.restype = wt.BOOL
    user32.SwitchToThisWindow.argtypes = [wt.HWND, wt.BOOL]
    user32.SwitchToThisWindow.restype = None
    user32.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]
    user32.AttachThreadInput.restype = wt.BOOL
    user32.GetForegroundWindow.restype = wt.HWND
    user32.MonitorFromWindow.argtypes = [wt.HWND, wt.DWORD]
    user32.MonitorFromWindow.restype = wt.HMONITOR
    user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, wt.UINT]
    user32.SetWindowPos.restype = wt.BOOL
    user32.GetWindowPlacement.argtypes = [wt.HWND, ctypes.c_void_p]
    user32.GetWindowPlacement.restype = wt.BOOL
    user32.IsZoomed.argtypes = [wt.HWND]
    user32.IsZoomed.restype = wt.BOOL
    kernel32 = ctypes.windll.kernel32
    kernel32.GetCurrentThreadId.restype = wt.DWORD
except Exception:
    pass


def pids_for(proc, names):
    pids = []
    for n in names:
        info = proc.get(n)
        if info:
            pids.extend(info["pids"])
    return pids


def _window_candidates(pids):
    """找出属于这些 PID 的顶层主窗口候选（含最小化、隐藏到托盘的窗口）。
    排除 owned 窗口 / 工具窗口 / 过小窗口；有标题或可见的 Chromium 顶层窗口才算候选。
    返回按「更可能是主窗口」排序的 [(hwnd, visible, iconic, title)]。"""
    want = set(pids or ())
    if not want:
        return []
    cands = []

    def cb(hwnd, lparam):
        try:
            pid = wt.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value not in want:
                return True
            if user32.GetWindow(hwnd, GW_OWNER):
                return True
            if user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW:
                return True
            vis = bool(user32.IsWindowVisible(hwnd))
            iconic = bool(user32.IsIconic(hwnd))
            n = user32.GetWindowTextLengthW(hwnd)
            title = ""
            if n > 0:
                buf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, buf, n + 1)
                title = buf.value
            cls_buf = ctypes.create_unicode_buffer(128)
            user32.GetClassNameW(hwnd, cls_buf, 128)
            cname = cls_buf.value
            # 主窗口：有标题，或可见的 Electron/Chromium 顶层窗口（启动加载中标题为空）
            if not title and (not vis or not cname.startswith("Chrome_WidgetWin")):
                return True
            r = _RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            w, h = r.right - r.left, r.bottom - r.top
            # 最小化时窗口矩形在 (-32000, -32000) 且尺寸只有图标那么小，不能用尺寸过滤
            if not iconic and (w < 80 or h < 60):
                return True
            area = 0 if iconic else max(0, w) * max(0, h)
            big = 1 if (not iconic and w >= 320 and h >= 200) else 0
            # 可见 > 有标题 > 最小化状态（说明是用户可见的主窗口，不是隐藏辅助窗口）> 尺寸大
            score = (1 if vis else 0, 1 if title else 0, 1 if iconic else 0, big, area)
            cands.append((score, hwnd, vis, iconic, title))
        except Exception:
            pass
        return True

    try:
        user32.EnumWindows(WNDENUMPROC(cb), 0)
    except Exception:
        return []
    cands.sort(key=lambda x: x[0], reverse=True)
    return [(h, vis, ic, t) for _, h, vis, ic, t in cands]


def _bring_to_front(h):
    """把窗口切到前台。不挂接目标应用线程的输入队列：AttachThreadInput 会让两个进程
    共享输入状态，恢复隐藏/最小化的 Electron 窗口时可能让页面失去响应或假死。
    点击面板时 AgentWatch 是当前前台进程，直接 BringWindowToTop + SetForegroundWindow
    即可生效；只有失败时才临时挂接「当前前台线程」（不碰目标线程）兜底。"""
    try:
        for _ in range(3):
            user32.BringWindowToTop(h)
            user32.SetForegroundWindow(h)
            if user32.GetForegroundWindow() == h:
                return True
            time.sleep(0.05)
        cur = kernel32.GetCurrentThreadId()
        fg = user32.GetForegroundWindow()
        fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        if fg_tid and fg_tid != cur:
            if user32.AttachThreadInput(cur, fg_tid, True):
                try:
                    user32.BringWindowToTop(h)
                    user32.SetForegroundWindow(h)
                finally:
                    user32.AttachThreadInput(cur, fg_tid, False)
    except Exception:
        pass
    return user32.GetForegroundWindow() == h


def focus_window(pids):
    """把属于 pids 的应用主窗口打开并最大化置前。
    覆盖三种状态：正常显示/最大化、最小化（IsIconic）、关闭到托盘被隐藏
    （IsWindowVisible=False 但进程与窗口句柄仍在）。
    隐藏/最小化的窗口先显示并还原，等应用处理完显示事件（Electron/Chromium 需要恢复
    渲染与布局）后再最大化，避免「显示」与「最大化」紧挨着导致页面停在不可交互的半恢复状态。"""
    for h, vis, iconic, title in _window_candidates(pids):
        try:
            shown = bool(user32.IsWindowVisible(h)) and not bool(user32.IsIconic(h))
            if not shown:
                if bool(user32.IsWindowVisible(h)) or bool(user32.IsIconic(h)):
                    # 最小化（含最小化后隐藏到托盘）：RESTORE 同时负责显示与还原
                    user32.ShowWindow(h, SW_RESTORE)
                else:
                    # 单纯隐藏：SW_SHOW 保留原来的窗口状态（若原本最大化则直接最大化显示）
                    user32.ShowWindow(h, SW_SHOW)
                time.sleep(0.20)   # 给应用足够时间处理显示/还原、恢复渲染
                if not user32.IsWindowVisible(h):
                    user32.ShowWindow(h, SW_SHOW)
                    time.sleep(0.15)
                if user32.IsIconic(h):
                    user32.ShowWindow(h, SW_RESTORE)
                    time.sleep(0.15)
            user32.ShowWindow(h, SW_MAXIMIZE)   # 从面板打开一律最大化
            time.sleep(0.08)
            if user32.IsWindowVisible(h) and not user32.IsIconic(h):
                _bring_to_front(h)
                return True
        except Exception:
            continue
    return False


class _WINDOWPLACEMENT(ctypes.Structure):
    _fields_ = [
        ("length", wt.UINT),
        ("flags", wt.UINT),
        ("showCmd", wt.UINT),
        ("ptMinPosition", _POINT),
        ("ptMaxPosition", _POINT),
        ("rcNormalPosition", _RECT),
    ]


SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
MONITOR_DEFAULTTONEAREST = 2


def _window_monitor_work(h):
    """窗口当前所在显示器的工作区 (l, t, r, b)；取不到返回 None。"""
    try:
        hm = user32.MonitorFromWindow(h, MONITOR_DEFAULTTONEAREST)
        return monitor_work(hm)
    except Exception:
        return None


def _move_window_to_work(h, work, maximize=True):
    """把窗口还原后移进 work 这台显示器的工作区（保留原正常尺寸并居中，放不下就夹进工作区），
    再最大化。用于应用被唤醒后自己把窗口搬到了别的显示器的情况：直接 SW_MAXIMIZE 会原地
    最大化到那台屏上去。先还原 → SetWindowPos 跨屏移动 → 再最大化，Windows 会按窗口当前
    所在显示器最大化，跨 DPI 显示器也能落对屏。"""
    try:
        l, t, r, b = work
        ww, wh = max(1, r - l), max(1, b - t)
        nw = nh = 0
        wp = _WINDOWPLACEMENT()
        wp.length = ctypes.sizeof(_WINDOWPLACEMENT)
        if user32.GetWindowPlacement(h, ctypes.byref(wp)):
            nw = wp.rcNormalPosition.right - wp.rcNormalPosition.left
            nh = wp.rcNormalPosition.bottom - wp.rcNormalPosition.top
        if nw <= 0 or nh <= 0:
            rc = _RECT()
            if user32.GetWindowRect(h, ctypes.byref(rc)):
                nw, nh = rc.right - rc.left, rc.bottom - rc.top
        nw = max(320, min(nw or 1200, ww))
        nh = max(200, min(nh or 800, wh))
        x = l + (ww - nw) // 2
        y = t + (wh - nh) // 2
        if user32.IsZoomed(h):
            user32.ShowWindow(h, SW_RESTORE)
            time.sleep(0.06)
        user32.SetWindowPos(h, 0, int(x), int(y), int(nw), int(nh), SWP_NOZORDER | SWP_NOACTIVATE)
        time.sleep(0.08)
        if maximize:
            user32.ShowWindow(h, SW_MAXIMIZE)
            time.sleep(0.08)
        return True
    except Exception:
        return False


def _hidden_main_window(pids):
    """主窗口是否处于「关闭到托盘」的隐藏状态（被应用自己隐藏，IsWindowVisible=False）；
    是则返回其句柄，否则 None。隐藏前若处于最小化，会同时带 IsIconic 标记，同样算隐藏：
    这种窗口用 SW_RESTORE 直接显示出来页面一样会假死。"""
    cands = _window_candidates(pids)
    if not cands:
        return None
    h, vis, iconic, title = cands[0]
    if not vis:
        return h
    return None


# 点击面板时，如果应用未运行（或没有可用窗口），用下面的配置启动/唤醒它。
# 先尝试常见安装路径的 exe；都不存在时用 Store/UWP 风格的 AppID 通过 shell 激活。
# "wake": "reactivate" 的应用（Electron/Chromium 系）在关闭到托盘后不能用 Win32 ShowWindow
# 直接显示（页面会假死，见 _reactivate_worker），改为再次激活应用让它自己显示窗口。
LAUNCH_TARGETS = {
    "workbuddy": {
        "exe": [r"%ProgramFiles%\WorkBuddy\WorkBuddy.exe",
                r"%LOCALAPPDATA%\Programs\WorkBuddy\WorkBuddy.exe"],
        "appid": ["WorkBuddy.WorkBuddy"],
    },
    "chatgpt": {
        "exe": [r"%LOCALAPPDATA%\Programs\ChatGPT\ChatGPT.exe"],
        "appid": ["OpenAI.Codex_2p2nqsd0c76g0!App"],
        "wake": "reactivate",
    },
    "grok": {
        "exe": [r"%ProgramFiles%\Grok Bot\Grok Bot.exe",
                r"%LOCALAPPDATA%\Programs\Grok Bot\Grok Bot.exe"],
        "appid": ["com.anysphere.sand"],
        "wake": "reactivate",
    },
    "cursor": {
        "exe": [r"%LOCALAPPDATA%\Programs\cursor\Cursor.exe",
                r"%LOCALAPPDATA%\Programs\Cursor\Cursor.exe",
                r"%ProgramFiles%\Cursor\Cursor.exe"],
        "appid": ["Anysphere.Cursor"],
        "wake": "reactivate",
    },
    "antigravity": {
        "exe": [r"%LOCALAPPDATA%\Programs\antigravity\Antigravity.exe",
                r"%ProgramFiles%\Antigravity\Antigravity.exe"],
        "appid": ["electron.app.Antigravity"],
        "wake": "reactivate",
    },
    "gemini": {
        # 官方桌面端装在 %LOCALAPPDATA%\Google\Gemini\app-<版本>\ 下，版本号会随更新变化，
        # 顶层 Gemini.exe 是启动器桩（注册表 DisplayIcon 也指向它），通配路径兜底
        "exe": [r"%LOCALAPPDATA%\Google\Gemini\Gemini.exe",
                r"%LOCALAPPDATA%\Google\Gemini\GeminiAppLauncher.exe",
                r"%LOCALAPPDATA%\Google\Gemini\app-*\Gemini.exe"],
        "appid": ["com.google.Gemini"],
        "wake": "reactivate",
    },
}


def _wake_mode(key):
    """应用的唤醒方式："reactivate" 表示隐藏到托盘后要借应用自身激活来恢复显示。"""
    return (LAUNCH_TARGETS.get(key) or {}).get("wake")


def _launch_env():
    """启动 Electron 类应用前清理可能继承的环境变量：从 WorkBuddy 等基于 Electron 的
    终端启动 AgentWatch 时会带上 ELECTRON_RUN_AS_NODE，导致新启动的应用秒退。"""
    env = dict(os.environ)
    for k in ("ELECTRON_RUN_AS_NODE", "NODE_OPTIONS"):
        env.pop(k, None)
    return env


def _registry_exes(exe_names):
    """从注册表（App Paths、卸载项的 DisplayIcon）找出已安装 exe 的完整路径，
    覆盖安装在非默认目录（例如其他盘符/自定义目录）的应用。"""
    want = {n.lower() for n in exe_names}
    found = []

    def add(path):
        try:
            path = os.path.expandvars(str(path or "").strip().strip('"'))
            if "," in path:                       # DisplayIcon 形如 "C:\...\App.exe,0"
                path = path.rsplit(",", 1)[0].strip().strip('"')
            if path and os.path.basename(path).lower() in want and os.path.isfile(path) and path not in found:
                found.append(path)
        except Exception:
            pass

    try:
        import winreg
    except Exception:
        return found
    ap = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for n in exe_names:
            for view in (0, getattr(winreg, "KEY_WOW64_32KEY", 0)):
                try:
                    with winreg.OpenKey(root, ap + "\\" + n, 0, winreg.KEY_READ | view) as k:
                        add(winreg.QueryValueEx(k, "")[0])
                except Exception:
                    pass
    for root, prefix in ((winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\"),
                         (winreg.HKEY_CURRENT_USER, "Software\\"),
                         (winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\WOW6432Node\\")):
        sub = prefix + r"Microsoft\Windows\CurrentVersion\Uninstall"
        try:
            with winreg.OpenKey(root, sub) as k:
                i = 0
                while True:
                    try:
                        name = winreg.EnumKey(k, i)
                    except OSError:
                        break
                    i += 1
                    try:
                        with winreg.OpenKey(root, sub + "\\" + name) as sk:
                            try:
                                add(winreg.QueryValueEx(sk, "DisplayIcon")[0])
                            except OSError:
                                pass
                    except Exception:
                        pass
        except Exception:
            pass
    return found


def launch_app(key):
    """启动（或通过单实例机制激活）被监控应用；成功发出启动请求返回 True。"""
    spec = LAUNCH_TARGETS.get(key)
    if not spec:
        return False
    raws = spec.get("exe", ())
    exes = []
    for raw in raws:
        p = os.path.expandvars(raw)
        if "*" in p:
            # 版本号目录（如 app-*\Gemini.exe）：取排序最靠后的匹配
            for hit in sorted(glob.glob(p), reverse=True):
                if os.path.isfile(hit) and hit not in exes:
                    exes.append(hit)
            continue
        if os.path.isfile(p) and p not in exes:
            exes.append(p)
    for p in _registry_exes([os.path.basename(os.path.expandvars(raw)) for raw in raws]):
        if p not in exes:
            exes.append(p)
    for exe in exes:
        try:
            subprocess.Popen([exe], cwd=os.path.dirname(exe), env=_launch_env(), close_fds=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        except Exception:
            pass
    for appid in spec.get("appid", ()):
        try:
            subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + appid], close_fds=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        except Exception:
            pass
    return False


def _wake_worker(key, proc_names, had_pids):
    """后台等待并打开应用（不阻塞面板）：
    1) 进程还在但没有可用窗口：先等一会儿窗口出现（可能正在启动/重建窗口）；
    2) 仍未出现或进程不在：启动/激活应用；
    3) 轮询窗口出现后恢复/最大化/置前，稳定约 2 秒后再确认一次（应对启动画面与首启动抢焦点）。"""
    if had_pids:
        for _ in range(8):
            if focus_window(P.live_pids(proc_names)):
                return
            time.sleep(0.25)
    launch_app(key)
    seen_at = None
    deadline = time.time() + 25.0
    while time.time() < deadline:
        time.sleep(0.3)
        pids = P.live_pids(proc_names)
        if not pids:
            continue
        if focus_window(pids):
            now = time.time()
            if seen_at is None:
                seen_at = now
            elif now - seen_at >= 2.0:
                time.sleep(0.5)
                focus_window(P.live_pids(proc_names) or pids)
                return
        else:
            seen_at = None


_wake_lock = threading.Lock()
_waking = set()


def start_wake(key, proc_names, had_pids):
    """同一应用同时只跑一个唤醒线程；应用启动过程中重复点击不会重复启动。"""
    with _wake_lock:
        if key in _waking:
            return
        _waking.add(key)

    def run():
        try:
            _wake_worker(key, proc_names, had_pids)
        except Exception:
            pass
        finally:
            with _wake_lock:
                _waking.discard(key)

    threading.Thread(target=run, daemon=True, name="AgentWatchWake-%s" % key).start()


def _reactivate_worker(key, proc_names, pids):
    """关闭到托盘的 Electron 应用：用 Win32 ShowWindow 直接显示隐藏窗口，窗口虽然能出现，
    但 Chromium 页面会停在隐藏时的状态——画面正常，鼠标悬停/点击/滚动全无反应（假死）。
    改为「再次激活应用」：Electron 单实例回调（second-instance）会自己 show/focus 已有窗口，
    渲染与输入随之恢复；等应用自己把窗口显示出来后再最大化并置前。

    另外：部分应用（实测 Gemini 桌面端）在 second-instance 激活时会把窗口搬到自己实现的
    「鼠标光标所在显示器」；而点击 AgentWatch 时鼠标在面板那台屏上，于是从主屏关闭的 Gemini
    会在副屏被唤醒。所以唤醒前先记下主窗口原来所在的显示器，应用显示后若发现窗口换了屏，
    先把它挪回原显示器再最大化。"""
    orig_work = None
    before = _window_candidates(pids)
    if before:
        orig_work = _window_monitor_work(before[0][0])
    launch_app(key)
    deadline = time.time() + 2.5
    while time.time() < deadline:
        time.sleep(0.12)
        cur_pids = P.live_pids(proc_names) or pids
        cands = _window_candidates(cur_pids)
        if not cands:
            continue
        h, vis, iconic, title = cands[0]     # 只关心主窗口候选
        if vis and not iconic:
            time.sleep(0.20)                 # 等应用完成显示/首帧（以及它自己的重新最大化）
            if orig_work and _window_monitor_work(h) != orig_work:
                _move_window_to_work(h, orig_work, maximize=True)
                if _window_monitor_work(h) != orig_work:   # 再确认一次，防止应用延迟搬回去
                    _move_window_to_work(h, orig_work, maximize=True)
            else:
                user32.ShowWindow(h, SW_MAXIMIZE)
                time.sleep(0.08)
            _bring_to_front(h)
            return
    # 应用没有自己显示窗口（没有单实例回调等）：退回 Win32 显示路径
    focus_window(P.live_pids(proc_names) or pids)


def start_reactivate(key, proc_names, pids):
    """后台唤醒关闭到托盘的应用；同一应用同时只跑一个唤醒线程。"""
    with _wake_lock:
        if key in _waking:
            return
        _waking.add(key)

    def run():
        try:
            _reactivate_worker(key, proc_names, pids)
        except Exception:
            pass
        finally:
            with _wake_lock:
                _waking.discard(key)

    threading.Thread(target=run, daemon=True, name="AgentWatchReactivate-%s" % key).start()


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
        _wa = work_area()
        self.toast_scale = dpi_scale_at(_wa[2] - 2, _wa[3] - 2, self.scale)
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

    def TS(self, v):
        return int(round(v * self.toast_scale))

    def _init_fonts(self):
        s = self.scale
        self.f_title = tkfont.Font(family="Segoe UI", size=-int(12 * s), weight="bold")
        self.f_small = tkfont.Font(family="Microsoft YaHei UI", size=-int(10 * s))
        self.f_app = tkfont.Font(family="Microsoft YaHei UI", size=-int(13 * s), weight="bold")
        self.f_status = tkfont.Font(family="Microsoft YaHei UI", size=-int(11 * s))
        self.f_detail = tkfont.Font(family="Microsoft YaHei UI", size=-int(10 * s))
        self._init_toast_fonts()

    def _init_toast_fonts(self):
        s = self.toast_scale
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
        self._draw_panel()

    def _draw_panel(self):
        """在当前 self.scale 下绘制面板和迷你胶囊的全部图元。
        只清空/重画图元、不销毁画布，拖拽中途跨 DPI 重建时 Tk 的鼠标抓取才不会丢。"""
        W, H = self.S(PANEL_W), self.S(PANEL_H)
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

        # 每个被监控应用一行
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
        TS = self.TS
        W, H = TS(TOAST_W), TS(100)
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
        self._round_rect(c, 1, 1, W - 1, H - 1, TS(14), fill=C_TOAST_BG, outline=C_TOAST_BORDER, width=1)
        # 左侧强调色条
        self.t_bar = c.create_rectangle(TS(10), TS(14), TS(13), H - TS(14), fill=C_WORK, outline="")
        self.t_dot = c.create_oval(0, 0, 0, 0, fill=C_WORK, outline="")
        self.t_title = c.create_text(0, 0, text="", anchor="w", font=self.f_t_title, fill=C_TOAST_TITLE)
        self.t_time = c.create_text(W - TS(16), 0, text="", anchor="e", font=self.f_t_meta, fill=C_TOAST_SUB)
        self.t_meta = c.create_text(0, 0, text="", anchor="w", font=self.f_t_meta, fill=C_TOAST_SUB)
        self.t_line1 = c.create_text(0, 0, text="", anchor="w", font=self.f_t_body, fill=C_TOAST_BODY)
        self.t_line2 = c.create_text(0, 0, text="", anchor="w", font=self.f_t_body, fill=C_TOAST_BODY)

    def _toast_geometry(self, offset_px, alpha):
        wa_l, wa_t, wa_r, wa_b = work_area()
        x = wa_r - self.toast_w - self.TS(16) + offset_px
        y = wa_b - self.toast_h - self.TS(16)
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
        TS = self.TS
        accent = ev.get("accent") or C_WORK
        c.itemconfigure(self.t_bar, fill=accent)
        c.coords(self.t_dot, TS(22), TS(25), TS(22) + TS(8), TS(25) + TS(8))
        c.itemconfigure(self.t_dot, fill=accent)
        c.coords(self.t_title, TS(38), TS(25))
        c.itemconfigure(self.t_title, text="%s · 任务完成" % ev.get("app", ""))
        c.coords(self.t_time, self.toast_w - TS(16), TS(25))
        c.itemconfigure(self.t_time, text=time.strftime("%H:%M:%S", time.localtime(ev.get("at", time.time()))))
        meta = "点击定位到应用"
        if ev.get("duration") is not None:
            meta = "耗时 %s  ·  %s" % (fmt_dur(ev["duration"]), meta)
        c.coords(self.t_meta, TS(18), TS(45))
        c.itemconfigure(self.t_meta, text=meta)
        lines = wrap_lines(ev.get("summary") or "任务已结束", self.f_t_body, self.toast_w - TS(36), 2)
        c.coords(self.t_line1, TS(18), TS(65))
        c.itemconfigure(self.t_line1, text=lines[0] if lines else "")
        c.coords(self.t_line2, TS(18), TS(82))
        c.itemconfigure(self.t_line2, text=lines[1] if len(lines) > 1 else "")
        self._toast_alpha = 0.05
        self.toast.deiconify()
        self.toast.lift()
        self._toast_geometry(self.TS(26), 0.05)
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
            self._toast_geometry(int(self.TS(26) * (1 - ease)), self._toast_alpha)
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
            self._toast_geometry(int(self.TS(18) * p), 1.0 - p * 0.95)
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
        self._bind_canvas_events()
        self._menu = tk.Menu(self.root, tearoff=0, font=self.f_small)
        self.var_sound = tk.BooleanVar(value=bool(self.cfg.get("sound")))
        self.var_auto = tk.BooleanVar(value=autostart_enabled())

    def _bind_canvas_events(self):
        for canvas in (self.panel, self.pill):
            canvas.bind("<Button-1>", self._on_press)
            canvas.bind("<B1-Motion>", self._on_drag)
            canvas.bind("<ButtonRelease-1>", self._on_release)
            canvas.bind("<Button-3>", self._on_menu)
            canvas.bind("<Double-Button-1>", self._on_double)
        self.panel.bind("<Motion>", self._on_motion)
        self.panel.bind("<Leave>", self._on_leave)
        self.toast_canvas.bind("<Button-1>", lambda e: self._dismiss_toast(True))

    # ---- 多显示器 / 每显示器 DPI ----
    def _cur_size(self):
        if self.collapsed:
            return self.S(PILL_W), self.S(PILL_H)
        return self.S(PANEL_W), self.S(PANEL_H)

    def _work_rect_at(self, x, y):
        return work_rect_at(x, y)

    def _clamp_to_monitor(self, nx, ny, cx, cy):
        """把窗口左上角夹在光标所在显示器的工作区内，窗口始终完整可见。"""
        ml, mt, mr, mb = self._work_rect_at(cx, cy)
        w, h = self._cur_size()
        nx = max(ml, min(max(ml, mr - w), nx))
        ny = max(mt, min(max(mt, mb - h), ny))
        return nx, ny

    def _rebuild_panel(self, new_scale):
        """DPI 变化时按新缩放重绘面板（字体、画布、所有坐标都是按当前 scale 生成的）。
        清空图元原地重画而不是销毁画布：拖拽过程中跨屏重建时鼠标抓取不会中断。"""
        x, y = getattr(self, "pos_x", 0), getattr(self, "pos_y", 0)
        self.scale = new_scale
        for wdg in (self.panel, self.pill):
            try:
                wdg.delete("all")
            except Exception:
                pass
        self.panel.config(width=self.S(PANEL_W), height=self.S(PANEL_H))
        self.pill.config(width=self.S(PILL_W), height=self.S(PILL_H))
        self._init_fonts()
        self._draw_panel()
        if self.collapsed:
            self._show_collapsed()
        else:
            self._show_expanded()
        self._place(x, y)
        try:
            self.refresh_panel()
        except Exception:
            pass

    def _cross_dpi(self, cx, cy, new_scale, base_x=None, base_y=None):
        """按 (cx, cy) 处显示器的 DPI 重建面板，并保持光标在窗口内的相对位置不变。
        (base_x, base_y) 是重建前（旧缩放下）窗口应在的左上角，缺省取当前位置。
        返回 (wx, wy, gx, gy)：新的窗口左上角与光标在窗口内的偏移。"""
        old = self.scale
        if base_x is None:
            base_x, base_y = self.pos_x, self.pos_y
        gx = int(round((cx - base_x) * new_scale / old))
        gy = int(round((cy - base_y) * new_scale / old))
        self._rebuild_panel(new_scale)
        return cx - gx, cy - gy, gx, gy

    def _ensure_toast_scale(self):
        """通知卡片固定弹在主屏右下角，按主屏 DPI 单独缩放。"""
        wa_l, wa_t, wa_r, wa_b = work_area()
        target = dpi_scale_at(wa_r - 2, wa_b - 2, self.toast_scale)
        if abs(target - self.toast_scale) < 0.01:
            return
        self.toast_scale = target
        self.toast_active = None
        try:
            self.toast.destroy()
        except Exception:
            pass
        self._init_toast_fonts()
        self._build_toast()
        self.toast_canvas.bind("<Button-1>", lambda e: self._dismiss_toast(True))

    def _move_and_sync(self, x, y):
        """把面板放到 (x, y)，并按目标显示器 DPI 调整缩放后夹进工作区。"""
        self._place(x, y)
        pt = (x + 30, y + 20)
        sc = dpi_scale_at(pt[0], pt[1], self.scale)
        if abs(sc - self.scale) > 0.01:
            self._rebuild_panel(sc)
        nx, ny = self._clamp_to_monitor(x, y, pt[0], pt[1])
        self._place(nx, ny)

    def _sync_window_scale(self):
        """轮询时兜底：窗口所在显示器 DPI 变了（或位置被系统挪动）就重新适配。"""
        if getattr(self, "_press", None):
            return
        pt = (self.pos_x + 30, self.pos_y + 20)
        sc = dpi_scale_at(pt[0], pt[1], self.scale)
        if abs(sc - self.scale) > 0.01:
            self._rebuild_panel(sc)
            nx, ny = self._clamp_to_monitor(self.pos_x, self.pos_y, pt[0], pt[1])
            self._place(nx, ny)
        self._ensure_toast_scale()

    def _apply_layout_initial(self):
        wa_l, wa_t, wa_r, wa_b = work_area()
        if self.collapsed:
            self._show_collapsed()
        else:
            self._show_expanded()
        x, y = self.cfg.get("x"), self.cfg.get("y")
        if x is None or y is None or not self._on_screen(x, y):
            sc = dpi_scale_at(wa_r - 2, wa_b - 2, self.scale)
            w = int(round((PILL_W if self.collapsed else PANEL_W) * sc))
            x = wa_r - w - int(round(20 * sc))
            y = wa_t + int(round(48 * sc))
        self._move_and_sync(x, y)
        self._place_w = self._cur_size()[0]

    def _on_screen(self, x, y):
        """保存的位置是否还落在某台显示器上（支持副屏的负坐标）。"""
        return monitor_from_point(x + 30, y + 20, nearest=False) is not None

    def _place(self, x, y):
        self.root.geometry("+%d+%d" % (int(x), int(y)))
        self.pos_x, self.pos_y = int(x), int(y)

    def _show_expanded(self):
        self.pill.pack_forget()
        self.panel.pack()
        self.root.geometry("%dx%d" % (self.S(PANEL_W), self.S(PANEL_H)))
        self.cfg["collapsed"] = False
        self.collapsed = False

    def _show_collapsed(self):
        self.panel.pack_forget()
        self.pill.pack()
        self.root.geometry("%dx%d" % (self.S(PILL_W), self.S(PILL_H)))
        self.cfg["collapsed"] = True
        self.collapsed = True

    def _toggle_collapse(self):
        ml, mt, mr, mb = self._work_rect_at(self.pos_x + 30, self.pos_y + 20)
        old_w, old_h = self._cur_size()
        right = self.pos_x + old_w
        self.cfg["collapsed"] = not self.collapsed
        if self.collapsed:
            self._show_expanded()
        else:
            self._show_collapsed()
        w, h = self._cur_size()
        x = max(ml, min(mr - w, right - w))
        nx, ny = self._clamp_to_monitor(x, self.pos_y, self.pos_x + 30, self.pos_y + 20)
        self._place(nx, ny)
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
        self._drag_last = (e.x_root, e.y_root)
        self._dragged = False

    def _on_drag(self, e):
        px, py, wx, wy, ex, ey = self._press
        dx, dy = e.x_root - px, e.y_root - py
        if abs(dx) + abs(dy) > 4:
            self._dragged = True
        if not self._dragged:
            return
        # 光标跨到另一台 DPI 不同的显示器：按新显示器重建尺寸，并保持抓住的位置不跳。
        # 拖拽过程中不做工作区夹取（否则窗口贴边停住、光标会跑出窗口，导致后续拖动/松开事件丢失），
        # 统一在松开时按光标所在显示器夹取。
        new_scale = dpi_scale_at(e.x_root, e.y_root, self.scale)
        if abs(new_scale - self.scale) > 0.01:
            wx, wy, gx, gy = self._cross_dpi(e.x_root, e.y_root, new_scale,
                                             wx + dx, wy + dy)
            px, py, ex, ey = e.x_root, e.y_root, gx, gy
            self._press = (px, py, wx, wy, ex, ey)
            nx, ny = wx, wy
        else:
            nx, ny = wx + dx, wy + dy
        self._drag_last = (e.x_root, e.y_root)
        self._place(nx, ny)

    def _on_release(self, e):
        if getattr(self, "_press", None):
            try:
                self.root.grab_release()
            except Exception:
                pass
        dragged = getattr(self, "_dragged", False)
        self._press = None
        if dragged:
            cx, cy = e.x_root, e.y_root
            # 松开前可能还有未处理的最后一点位移：用松开的坐标补齐窗口位置
            lx, ly = getattr(self, "_drag_last", None) or (cx, cy)
            nx, ny = self.pos_x + (cx - lx), self.pos_y + (cy - ly)
            new_scale = dpi_scale_at(cx, cy, self.scale)
            if abs(new_scale - self.scale) > 0.01:
                nx, ny, _, _ = self._cross_dpi(cx, cy, new_scale, nx, ny)
            nx, ny = self._clamp_to_monitor(nx, ny, cx, cy)
            self._place(nx, ny)
            self._save_cfg()
            return
        if self.collapsed:
            self._toggle_collapse()
            return
        # 标题栏：除最右侧 ✕ 隐藏到托盘外，点击标题区域任意位置都收起为迷你条
        W = self.S(PANEL_W)
        if e.y <= self.S(HEADER_H):
            if e.x >= W - self.S(30):
                self._hide_to_tray()       # ✕ -> 缩到右下角托盘
            else:
                self._toggle_collapse()    # 标题/状态/— 任意位置 -> 迷你胶囊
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
        over_col = in_hdr and not over_close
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
                # 关闭到托盘（隐藏）的 Electron 窗口：交给应用自己重新显示，避免页面假死
                if pids and _wake_mode(key) == "reactivate" and _hidden_main_window(pids):
                    start_reactivate(key, tuple(prov.proc_names), pids)
                    return
                if focus_window(pids):
                    return
                # 没找到可用窗口（进程不在 / 已彻底关闭 / 只剩托盘进程）：
                # 后台启动或唤醒，窗口出现后最大化置前，不阻塞面板交互
                start_wake(key, tuple(prov.proc_names), bool(pids))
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
        sc = dpi_scale_at(wa_r - 2, wa_b - 2, self.scale)
        w = int(round((PILL_W if self.collapsed else PANEL_W) * sc))
        x = wa_r - w - int(round(20 * sc))
        y = wa_t + int(round(48 * sc))
        self._move_and_sync(x, y)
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
        try:
            self._sync_window_scale()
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
                d_txt = "点击启动"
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
