# -*- coding: utf-8 -*-
"""
AgentWatch 数据采集层。

为每个被监控的应用提供一个 Provider：
  - WorkBuddy  : 解析 ~/.workbuddy/projects/**/*.jsonl 会话事件流
  - ChatGPT    : 解析 ~/.codex/sessions/**/rollout-*.jsonl 的 task_started / task_complete
  - Grok Bot   : 解析 ~/AppData/Roaming/Grok Bot/sand-client-persistence/*.blob 的 entries
  - Cursor     : 无本地可读的会话状态，用进程 CPU 活动推断（忙 -> 空闲 = 可能完成）

每个 Provider.poll(now, proc) 返回 (status_dict, events)。
events 是本次轮询新产生的完成事件列表：{key, app, summary, duration, at}
启动后的第一次观测只建立基线，不产生通知。
"""
import ctypes
import ctypes.wintypes as wt
import json
import os
import re
import time

HOME = os.environ.get("AGENTWATCH_HOME") or os.path.expanduser("~")

# --------------------------------------------------------------------------
# 进程采样：Toolhelp32 枚举进程 + GetProcessTimes 计算 CPU 占用
# --------------------------------------------------------------------------

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wt.DWORD),
        ("cntUsage", wt.DWORD),
        ("th32ProcessID", wt.DWORD),
        ("th32DefaultHeapID", ctypes.c_void_p),
        ("th32ModuleID", wt.DWORD),
        ("cntThreads", wt.DWORD),
        ("th32ParentProcessID", wt.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wt.DWORD),
        ("szExeFile", wt.WCHAR * 260),
    ]


kernel32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
kernel32.CreateToolhelp32Snapshot.restype = wt.HANDLE
kernel32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
kernel32.Process32FirstW.restype = wt.BOOL
kernel32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
kernel32.Process32NextW.restype = wt.BOOL
kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.GetProcessTimes.argtypes = [wt.HANDLE] + [ctypes.POINTER(wt.FILETIME)] * 4
kernel32.GetProcessTimes.restype = wt.BOOL
kernel32.CloseHandle.argtypes = [wt.HANDLE]
kernel32.CloseHandle.restype = wt.BOOL

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TH32CS_SNAPPROCESS = 0x00000002


def _ft(v):
    return (v.dwHighDateTime << 32) | v.dwLowDateTime


class ProcSampler:
    """周期性采样所有进程，按 exe 名小写聚合出 pids 与 CPU 占比（单核 = 1.0）。"""

    def __init__(self):
        self._prev = {}  # pid -> cpu seconds
        self._last_ts = None

    def _list(self):
        out = []
        snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if not snap or snap == wt.HANDLE(-1).value:
            return out
        try:
            entry = PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            ok = kernel32.Process32FirstW(snap, ctypes.byref(entry))
            while ok:
                out.append((entry.th32ProcessID, entry.szExeFile))
                ok = kernel32.Process32NextW(snap, ctypes.byref(entry))
        finally:
            kernel32.CloseHandle(snap)
        return out

    def _cpu_seconds(self, pid):
        h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            return None
        try:
            c, e, k, u = wt.FILETIME(), wt.FILETIME(), wt.FILETIME(), wt.FILETIME()
            if not kernel32.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(k), ctypes.byref(u)):
                return None
            return (_ft(k) + _ft(u)) / 1e7
        finally:
            kernel32.CloseHandle(h)

    def sample(self, now=None):
        now = now or time.time()
        dt = (now - self._last_ts) if self._last_ts else None
        cur = {}
        grouped = {}
        for pid, exe in self._list():
            name = exe.lower()
            if name.endswith(".exe"):
                name = name[:-4]
            cpu = self._cpu_seconds(pid)
            if cpu is None:
                continue
            cur[pid] = cpu
            g = grouped.setdefault(name, {"pids": [], "cpu": 0.0})
            g["pids"].append(pid)
            prev = self._prev.get(pid)
            if prev is not None and dt and dt > 0:
                g["cpu"] += max(0.0, cpu - prev) / dt
        self._prev = cur
        self._last_ts = now
        return grouped


# --------------------------------------------------------------------------
# 工具函数
# --------------------------------------------------------------------------

_MD_RE = re.compile(r"[*_`#>\[\]]|!\[.*?\]\(.*?\)|\((?:https?://)[^)]*\)")


def clean_summary(text, limit=96):
    """把 Markdown/多行文本压成一行适合展示的摘要。"""
    if not text:
        return ""
    s = str(text)
    s = re.sub(r"```.*?```", " ", s, flags=re.S)
    s = s.replace("\r", "\n")
    s = re.sub(r"\n+", " ", s)
    s = re.sub(r"\|?[\s:\-]*\|[\s:|\-]*\|?", " ", s)   # 表格分隔行 |---|---|
    s = s.replace("|", " ")
    s = _MD_RE.sub("", s)
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > limit:
        s = s[: limit - 1].rstrip() + "…"
    return s


def _read_tail(path, nbytes):
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - nbytes))
            return f.read().decode("utf-8", "ignore")
    except OSError:
        return ""


def _iter_json_lines_back(text, max_lines=400):
    lines = text.splitlines()
    for line in reversed(lines[-max_lines:]):
        line = line.strip()
        if not line:
            continue
        try:
            yield json.loads(line)
        except Exception:
            continue


def _iso_to_ts(s):
    try:
        from datetime import datetime
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


# --------------------------------------------------------------------------
# Provider 基类
# --------------------------------------------------------------------------


class BaseProvider:
    key = ""
    name = ""
    proc_names = ()
    accent = "#4DA3FF"

    def __init__(self):
        self.started = False          # 是否已完成启动基线
        self.state = "off"            # off / idle / working / done
        self.working_since = None
        self.done_at = None
        self.last_summary = ""
        self.last_event_id = None
        self.note = ""                # 副标题提示（如 "等待输入"）
        self.last_note = ""           # 最近一次完成时的备注

    # ---- 视图 ----
    def out(self):
        return {
            "key": self.key,
            "name": self.name,
            "accent": self.accent,
            "running": self.state != "off",
            "state": self.state,
            "since": self.working_since,
            "done_at": self.done_at,
            "summary": self.last_summary,
            "note": self.note,
        }

    # ---- 状态迁移 ----
    def _working(self, now, since=None):
        if self.state != "working":
            self.working_since = since if since else now
            self.note = ""
        elif since and self.working_since and since < self.working_since - 1:
            # 同一任务内出现更早的起点（例如刚读到 user 消息时间戳）
            self.working_since = since
        self.state = "working"

    def _idle(self, now, note=""):
        self.state = "idle"
        self.working_since = None
        self.note = note

    def _off(self):
        self.state = "off"
        self.working_since = None
        self.note = ""

    def _done(self, now, event_id, summary, events, msg_time=None, since_hint=None):
        """记录一次完成。只有非基线、且事件 ID 未处理过时才产生通知。"""
        duration = None
        start = self.working_since or since_hint
        if start:
            duration = max(0.0, now - start)
        first = not self.started
        fresh_event = (event_id != self.last_event_id)
        self.last_event_id = event_id
        self.done_at = msg_time or now
        self.working_since = None
        self.note = ""
        if summary:
            self.last_summary = summary
        if first:
            # 启动基线：只记录历史结果，不摆出"刚刚完成"的姿态
            self.state = "idle"
            return
        self.state = "done"
        if fresh_event:
            events.append({
                "key": self.key,
                "app": self.name,
                "accent": self.accent,
                "summary": self.last_summary,
                "duration": duration,
                "at": now,
            })

    @staticmethod
    def _cpu_of(proc, names):
        """把 proc_names 对应的多组进程信息合并，返回 (pids, cpu_fraction)。"""
        pids, cpu, hit = [], 0.0, False
        for n in names:
            info = proc.get(n)
            if info:
                hit = True
                pids.extend(info["pids"])
                cpu += info["cpu"]
        return hit, pids, cpu

    def poll(self, now, proc):
        out, events = self._poll(now, proc)
        if not self.started:
            self.started = True
        return out, events

    def _poll(self, now, proc):  # pragma: no cover - 抽象
        raise NotImplementedError


# --------------------------------------------------------------------------
# WorkBuddy
# --------------------------------------------------------------------------


class WorkBuddyProvider(BaseProvider):
    key = "workbuddy"
    name = "WorkBuddy"
    proc_names = ("workbuddy-app", "workbuddy")
    accent = "#4DA3FF"

    SCAN_EVERY = 2.0
    TAIL_BYTES = 64 * 1024
    DEBOUNCE = 4.0        # 仅旧版（无收尾事件）会话使用：助手消息落盘后再等一会
    STALE_WORKING = 600   # 文件这么久没动而最后事件仍是"进行中"，视为过期

    def __init__(self):
        super().__init__()
        self.root = os.path.join(HOME, ".workbuddy", "projects")
        self._next_scan = 0.0
        self._active = None
        self._cache_key = None
        self._cache_parsed = None

    def _scan(self, now):
        best = None
        try:
            for root, dirs, files in os.walk(self.root):
                for f in files:
                    if f.endswith(".jsonl"):
                        p = os.path.join(root, f)
                        try:
                            m = os.path.getmtime(p)
                        except OSError:
                            continue
                        if best is None or m > best[0]:
                            best = (m, p)
                rel = root[len(self.root):]
                if rel.count(os.sep) >= 1:
                    dirs[:] = []
        except OSError:
            pass
        self._active = best[1] if best else None
        self._next_scan = now + self.SCAN_EVERY

    def _parse(self, path, mtime):
        """返回 (kind, id, ts_seconds, text, extra) 或 None。

        WorkBuddy 每轮结束时会在助手消息之后追加 acp-terminal-state / context-usage；
        中途的说明性消息后面紧跟着 function_call（没有这两个收尾事件）。
        kind: working / assistant（extra = final / step / legacy）
        """
        text = _read_tail(path, self.TAIL_BYTES)
        saw_end = False
        has_markers = ("acp-terminal-state" in text) or ("context-usage" in text)
        for o in _iter_json_lines_back(text, 600):
            t = o.get("type")
            if t in ("acp-terminal-state", "context-usage"):
                saw_end = True
                continue
            if t == "message":
                role = o.get("role")
                ts = o.get("timestamp")
                ts = ts / 1000.0 if isinstance(ts, (int, float)) else mtime
                eid = o.get("id") or f"{t}-{ts}"
                if role == "user":
                    return ("working", eid, ts, None, "user")
                if role == "assistant":
                    parts = []
                    c = o.get("content")
                    if isinstance(c, list):
                        for it in c:
                            if isinstance(it, dict) and it.get("type") in ("output_text", "text"):
                                parts.append(it.get("text") or "")
                    elif isinstance(c, str):
                        parts.append(c)
                    text_out = "\n".join(parts) or (o.get("message") or "")
                    if saw_end:
                        mode = "final"
                    elif has_markers:
                        mode = "step"      # 中途说明，后面还会有工具调用
                    else:
                        mode = "legacy"    # 旧版本会话没有收尾事件，走防抖兜底
                    return ("assistant", eid, ts, text_out, mode)
                continue
            if t in ("reasoning", "function_call", "function_call_result"):
                ts = o.get("timestamp")
                ts = ts / 1000.0 if isinstance(ts, (int, float)) else mtime
                return ("working", o.get("id") or f"{t}-{ts}", ts, None, t)
        return None

    def _poll(self, now, proc):
        events = []
        running, _, _ = self._cpu_of(proc, self.proc_names)
        if not running:
            self._off()
            return self.out(), events
        if now >= self._next_scan or not self._active:
            self._scan(now)
        if not self._active:
            self._idle(now)
            return self.out(), events
        try:
            st = os.stat(self._active)
        except OSError:
            self._active = None
            self._idle(now)
            return self.out(), events

        key = (self._active, st.st_mtime_ns, st.st_size)
        if self._cache_key != key:
            self._cache_key = key
            self._cache_parsed = self._parse(self._active, st.st_mtime)
        p = self._cache_parsed

        if not p:
            self._idle(now)
            return self.out(), events

        kind, eid, ts, text, extra = p
        quiet = now - st.st_mtime

        if kind == "working":
            if quiet > self.STALE_WORKING:
                self._idle(now, "上次会话未正常收尾")
            else:
                since = ts if (ts and now - ts < 6 * 3600) else st.st_mtime
                self._working(now, since)
                self.note = {"user": "已收到指令", "reasoning": "思考中",
                             "function_call": "调用工具中", "function_call_result": "处理中"}.get(extra, "")
        else:  # assistant
            fresh = (now - ts) <= 20
            if extra == "step":
                # 中途说明，模型正在接着思考/调工具：保持执行中，绝不误报完成
                self._working(now, self.working_since or ts)
                self.note = "思考中"
            elif extra == "legacy" and fresh and quiet < self.DEBOUNCE:
                if self.state not in ("working",):
                    self._working(now, self.working_since or now)
            elif fresh:
                self._done(now, eid, clean_summary(text), events, msg_time=ts,
                           since_hint=self.working_since)
            else:
                # 历史消息，不算新完成
                self.last_event_id = eid
                self.last_summary = clean_summary(text) or self.last_summary
                self.state = "idle"
                self.done_at = ts
                self.working_since = None
                self.note = ""
        return self.out(), events


# --------------------------------------------------------------------------
# ChatGPT（Codex 桌面端）
# --------------------------------------------------------------------------


class CodexProvider(BaseProvider):
    key = "chatgpt"
    name = "ChatGPT"
    proc_names = ("chatgpt",)
    accent = "#10A37F"

    SCAN_EVERY = 3.0
    TAIL_BYTES = 128 * 1024
    STALE_WORKING = 900

    def __init__(self):
        super().__init__()
        self.root = os.path.join(HOME, ".codex", "sessions")
        self._next_scan = 0.0
        self._active = None
        self._cache_key = None
        self._cache_parsed = None

    def _scan(self, now):
        best = None
        try:
            for root, dirs, files in os.walk(self.root):
                for f in files:
                    if f.startswith("rollout-") and f.endswith(".jsonl"):
                        p = os.path.join(root, f)
                        try:
                            m = os.path.getmtime(p)
                        except OSError:
                            continue
                        if best is None or m > best[0]:
                            best = (m, p)
        except OSError:
            pass
        self._active = best[1] if best else None
        self._next_scan = now + self.SCAN_EVERY

    def _parse(self, path, mtime):
        text = _read_tail(path, self.TAIL_BYTES)
        for o in _iter_json_lines_back(text, 500):
            if o.get("type") != "event_msg":
                continue
            pl = o.get("payload")
            if not isinstance(pl, dict):
                continue
            pt = pl.get("type")
            if pt == "task_started":
                ts = _iso_to_ts(o.get("timestamp") or "") or mtime
                return ("working", "start:%s" % (pl.get("turn_id") or ts), ts, None)
            if pt == "task_complete":
                ts = _iso_to_ts(o.get("timestamp") or "") or mtime
                return ("done", "done:%s" % (pl.get("turn_id") or ts), ts,
                        pl.get("last_agent_message") or "")
            if pt == "user_message":
                ts = _iso_to_ts(o.get("timestamp") or "") or mtime
                return ("working", "user:%s" % ts, ts, None)
        return None

    def _poll(self, now, proc):
        events = []
        running, _, _ = self._cpu_of(proc, self.proc_names)
        if not running:
            self._off()
            return self.out(), events
        if now >= self._next_scan or not self._active:
            self._scan(now)
        if not self._active:
            self._idle(now)
            return self.out(), events
        try:
            st = os.stat(self._active)
        except OSError:
            self._active = None
            self._idle(now)
            return self.out(), events

        key = (self._active, st.st_mtime_ns, st.st_size)
        if self._cache_key != key:
            self._cache_key = key
            self._cache_parsed = self._parse(self._active, st.st_mtime)
        p = self._cache_parsed
        if not p:
            self._idle(now)
            return self.out(), events

        kind, eid, ts, text = p
        quiet = now - st.st_mtime
        if kind == "working":
            if quiet > self.STALE_WORKING:
                self._idle(now, "上次会话未正常收尾")
            else:
                self._working(now, ts if ts else st.st_mtime)
                self.note = "处理中"
        else:
            fresh = (now - ts) <= 20
            if fresh:
                self._done(now, eid, clean_summary(text), events, msg_time=ts)
            else:
                self.last_event_id = eid
                self.last_summary = clean_summary(text) or self.last_summary
                self.state = "idle"
                self.done_at = ts
                self.working_since = None
                self.note = ""
        return self.out(), events


# --------------------------------------------------------------------------
# Grok Bot
# --------------------------------------------------------------------------


class GrokProvider(BaseProvider):
    key = "grok"
    name = "Grok Bot"
    proc_names = ("grok bot",)
    accent = "#E6EAF2"

    SCAN_EVERY = 2.5
    QUIET_DONE = 10.0      # 助手文本输出后静默这么久且 CPU 回落 -> 视为完成
    CPU_LOW = 0.05
    STALE_WORKING = 300.0  # 最后一条事件这么久都没更新 -> 不再算执行中
    STALE_TEXT = 180.0     # 文本完成后超过这么久才被看到 -> 只作历史展示，不弹通知
    CANDIDATES = 6         # 每次扫描检查 mtime 最新的几个 blob

    def __init__(self):
        super().__init__()
        self.dir = os.path.join(HOME, "AppData", "Roaming", "Grok Bot", "sand-client-persistence")
        self._next_scan = 0.0
        self._active = None
        self._parsed = None
        self._last_ts = 0.0
        self._blob_cache = {}   # path -> (mtime_ns, size, last_ts, decisive)
        self._cpu_ema = 0.0
        self._turn_since = None

    def _parse_file(self, path):
        """返回 (last_activity_ts, decisive) 或 None。decisive = (kind, id, ts, text)。"""
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                o = json.load(f)
        except Exception:
            return None
        v = o.get("value") if isinstance(o, dict) else None
        if not isinstance(v, dict):
            return None
        entries = v.get("entries")
        if not isinstance(entries, list) or not entries:
            return None
        # 最新活动时间：最后一个条目的 timestampMs；没有就看 persistedAt
        last_ts = 0.0
        for e in reversed(entries[-5:]):
            if isinstance(e, dict) and isinstance(e.get("timestampMs"), (int, float)):
                last_ts = e["timestampMs"] / 1000.0
                break
        if not last_ts and isinstance(v.get("persistedAt"), (int, float)):
            last_ts = v["persistedAt"] / 1000.0

        # 从后往前找决定性的条目
        for e in reversed(entries[-12:]):
            if not isinstance(e, dict):
                continue
            k = e.get("kind")
            ts = e.get("timestampMs")
            ts = ts / 1000.0 if isinstance(ts, (int, float)) else last_ts
            if k == "message":
                role = e.get("role")
                if role == "user":
                    return last_ts, ("working", e.get("id"), ts, None)
                if role == "assistant" and e.get("isStreaming"):
                    return last_ts, ("working", e.get("id"), ts, None)
                continue
            if k == "user-attachment":
                return last_ts, ("working", e.get("id"), ts, None)
            if k == "send-message":
                m = e.get("message") or {}
                mtype = m.get("type")
                if mtype == "text":
                    return last_ts, ("assistant_text", e.get("id"), ts, m.get("content") or "")
                if mtype in ("user-form",):
                    # 往前找最近一条助手文本，作为最近结果展示
                    prev_text = None
                    for e2 in reversed(entries):
                        if not isinstance(e2, dict):
                            continue
                        if e2.get("kind") == "send-message":
                            m2 = e2.get("message") or {}
                            if m2.get("type") == "text" and m2.get("content"):
                                prev_text = m2.get("content")
                                break
                    return last_ts, ("await_input", e.get("id"), ts, prev_text)
                # 其它卡片的 send-message（tool 卡片等）说明还在进行
                return last_ts, ("working", e.get("id"), ts, None)
            if k in ("feedback", "event", "notice"):
                continue
            return last_ts, ("working", e.get("id"), ts, None)
        return last_ts, None

    def _scan(self, now):
        cands = []
        try:
            with os.scandir(self.dir) as it:
                for e in it:
                    if not e.name.endswith(".blob"):
                        continue
                    try:
                        if not e.is_file():
                            continue
                        st = e.stat()
                    except OSError:
                        continue
                    if st.st_size < 100:
                        continue
                    if now - st.st_mtime > 24 * 3600:
                        continue
                    cands.append((st.st_mtime, e.path, st.st_mtime_ns, st.st_size))
        except OSError:
            pass
        cands.sort(reverse=True)
        best = None  # (last_ts, path, decisive)
        new_cache = {}
        for _mt, path, mtime_ns, size in cands[: self.CANDIDATES]:
            ck = (mtime_ns, size)
            hit = self._blob_cache.get(path)
            if hit and hit[0] == ck:
                last_ts, decisive = hit[1], hit[2]
            else:
                r = self._parse_file(path)
                last_ts, decisive = (r if r else (0.0, None))
            new_cache[path] = (ck, last_ts, decisive)
            if decisive and last_ts and (best is None or last_ts > best[0]):
                best = (last_ts, path, decisive)
        self._blob_cache = new_cache
        if best:
            self._active, self._last_ts, self._parsed = best[1], best[0], best[2]
        else:
            self._active, self._last_ts, self._parsed = None, 0.0, None
        self._next_scan = now + self.SCAN_EVERY

    def _poll(self, now, proc):
        events = []
        running, _, cpu = self._cpu_of(proc, self.proc_names)
        if not running:
            self._off()
            return self.out(), events
        self._cpu_ema = 0.5 * self._cpu_ema + 0.5 * cpu

        if now >= self._next_scan:
            self._scan(now)
        p = self._parsed
        if not p:
            self._idle(now)
            return self.out(), events

        kind, eid, ts, text = p
        last_ts = self._last_ts or ts or now
        age_decisive = now - (ts or last_ts)     # 决定性条目距现在
        age_activity = now - last_ts             # 会话最后活动距现在

        if kind == "working":
            if age_decisive > self.STALE_WORKING and self._cpu_ema < self.CPU_LOW:
                self._idle(now, "上次任务已结束")
            else:
                since = ts if (ts and 0 <= age_decisive < 6 * 3600) else last_ts
                self._working(now, since)
                self._turn_since = since
                self.note = "处理中" if age_activity < 30 else "执行中（等待输出）"
        elif kind == "await_input":
            if text:
                self.last_summary = clean_summary(text) or self.last_summary
            self._idle(now, "等待你输入")
            self._turn_since = None
        elif kind == "assistant_text":
            # 可能仍在流式输出/执行工具：看静默时长（按条目时间）与 CPU
            if age_decisive < 2.0:
                self._working(now, self._turn_since or ts or last_ts)
                self.note = "输出中"
            elif age_decisive < self.QUIET_DONE or self._cpu_ema > self.CPU_LOW:
                if self.state != "working":
                    self._working(now, self._turn_since or ts or last_ts)
                self.note = "输出中" if age_decisive < 3 else "执行中"
            else:
                fresh = age_decisive <= 30
                if fresh:
                    self._done(now, eid, clean_summary(text), events, msg_time=ts,
                               since_hint=self._turn_since)
                else:
                    self.last_event_id = eid
                    self.last_summary = clean_summary(text) or self.last_summary
                    self.state = "idle"
                    self.done_at = ts
                    self.working_since = None
                    self.note = ""
                self._turn_since = None
        return self.out(), events


# --------------------------------------------------------------------------
# Cursor（纯活动推断）
# --------------------------------------------------------------------------


class CursorProvider(BaseProvider):
    key = "cursor"
    name = "Cursor"
    proc_names = ("cursor",)
    accent = "#B69CFF"

    BUSY_CPU = 0.07       # 单核占比
    IDLE_CPU = 0.02
    BUSY_TICKS = 3
    IDLE_HOLD = 8.0

    def __init__(self):
        super().__init__()
        self._ema = 0.0
        self._busy_ticks = 0
        self._low_since = None
        self._high_since = None
        self._task_seq = 0

    def _poll(self, now, proc):
        events = []
        running, _, cpu = self._cpu_of(proc, self.proc_names)
        if not running:
            self._off()
            self._ema = 0.0
            self._busy_ticks = 0
            self._low_since = None
            self._high_since = None
            return self.out(), events
        self._ema = 0.6 * self._ema + 0.4 * cpu

        if self.state in ("off", "idle", "done"):
            self._low_since = None
            if self._ema >= self.BUSY_CPU:
                self._busy_ticks += 1
                if self._high_since is None:
                    self._high_since = now
                if self._busy_ticks >= self.BUSY_TICKS:
                    self._task_seq += 1
                    self._working(now, self._high_since or now)
                    self.note = "检测到持续 CPU 活动"
            else:
                self._busy_ticks = 0
                self._high_since = None
                if self.state == "done":
                    pass
                else:
                    self._idle(now)
        elif self.state == "working":
            if self._ema <= self.IDLE_CPU:
                if self._low_since is None:
                    self._low_since = now
                if now - self._low_since >= self.IDLE_HOLD:
                    self._done(now, "cursor-act-%d" % self._task_seq,
                               "Cursor 的持续活动已停止，任务可能已完成", events,
                               since_hint=self._high_since)
                    self._busy_ticks = 0
                    self._high_since = None
                    self._low_since = None
            else:
                self._low_since = None
                self.note = "执行中（CPU %.0f%%）" % (self._ema * 100)
        return self.out(), events


def build_providers():
    return [WorkBuddyProvider(), CodexProvider(), GrokProvider(), CursorProvider()]
