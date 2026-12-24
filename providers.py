# -*- coding: utf-8 -*-
"""
AgentWatch 数据采集层。

为每个被监控的应用提供一个 Provider：
  - WorkBuddy  : 解析 ~/.workbuddy/projects/**/*.jsonl 会话事件流
  - ChatGPT    : 本地 Codex 会话读 ~/.codex/sessions/**/rollout-*.jsonl 的 task_started / task_complete
                 （并行跟踪最近多个主会话 rollout，按行增量解析；跳过 guardian_review / subagent 子会话，
                 不只看单个最新 mtime 文件）；
                 桌面端 ChatGPT 云端会话读桌面日志里本地 Work 会话路由的起止
                 （IAB_LIFECYCLE prepared local Work session route -> 执行中，canceled -> 结束；
                 conversationId 可能是 local-chatgpt:<uuid>、client-new-thread:<uuid> 或裸 UUID），
                 以及 ~/.codex/sqlite/codex.db 的 local_thread_catalog（完成时刷新标题与时间）
  - Grok Bot   : 解析 ~/AppData/Roaming/Grok Bot/sand-client-persistence/*.blob / *.kblob 的 entries
                 （新版 kblob 首行为存储 key，仅读 transcript.replicas；识别主智能体委派与 fromAgent 回报）
  - Antigravity: 读 ~/.gemini/antigravity/conversation_summaries.db 的 conversation_summaries
                 （status=RUNNING/BUSY/CANCELING -> 执行中；回到 IDLE 即完成，取 brain 下的
                 transcript.jsonl 最后一条助手回复作为摘要，标题兜底）
  - Gemini     : 读 %LOCALAPPDATA%/Google/Gemini/logs/gemini.log 的 turn_lifecycle 事件
                 （网页每轮对话 emit start -> 执行中，complete -> 完成；日志不含正文，摘要为固定文案）
  - Cursor     : 无本地可读的会话状态，用进程 CPU 活动推断（忙 -> 空闲 = 可能完成）
  （build_providers() 的返回顺序即面板从上到下的行顺序）

每个 Provider.poll(now, proc) 返回 (status_dict, events)。
events 是本次轮询新产生的完成事件列表：{key, app, summary, duration, at}
启动后的第一次观测只建立基线，不产生通知。
"""
import ctypes
import ctypes.wintypes as wt
import json
import os
import re
import sqlite3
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


def live_pids(names):
    """按 exe 名（不含 .exe，忽略大小写）即时查询当前 PID 列表。
    独立于 ProcSampler 的采样状态，供后台线程等待应用启动时轮询使用。"""
    want = set()
    for n in names:
        n = str(n).lower()
        if n.endswith(".exe"):
            n = n[:-4]
        want.add(n)
    out = []
    for pid, exe in ProcSampler()._list():
        n = exe.lower()
        if n.endswith(".exe"):
            n = n[:-4]
        if n in want:
            out.append(pid)
    return out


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
    # 本地 rollout 选择：桌面端会为自动审批（guardian_review）另写子会话 rollout，
    # 而且主会话大文件的 mtime 在 Windows 上可能滞后于实际写入，不能只看单个最新 mtime 文件。
    RECENT = 8                 # 每次扫描检查 mtime 最新的若干个主会话 rollout
    RECENT_WINDOW = 6 * 3600   # 只考虑最近这段时间修改过的 rollout
    HEAD_BYTES = 512 * 1024    # 读取首行 session_meta 的字节上限
    SEED_CHUNK = 256 * 1024    # 首次建立 rollout 状态时每次向前回读的字节数
    SEED_BYTES = 4 * 1024 * 1024  # 最多向前回读这么多字节去找最后一条生命周期事件

    # —— 桌面端 ChatGPT 云端模式（用于不写 rollout 的云端会话）——
    CATALOG_EVERY = 1.0      # local_thread_catalog 轮询间隔
    FRESH_DONE = 30.0        # 会话更新时间在这以内才算"刚刚完成"
    DONE_HOLD = 20.0         # 完成后"已完成"状态保持时长
    CANCEL_GRACE = 5.0       # 路由已取消、等待会话目录同步的宽限
    STALE_ROUTE = 1800.0     # 一直等不到 cancel 的会话视为过期
    LOG_KEEP = 45 * 60       # 只盯最近修改过的桌面日志
    LOG_RESCAN = 2.0         # 重新发现日志文件的间隔
    LOG_TAIL = 512 * 1024    # 首次发现日志时回读的尾部字节数

    # 桌面端日志里的会话路由 ID 有几种形态：
    #   local-chatgpt:<uuid>（旧版本地会话）/ client-new-thread:<uuid>（新建会话临时 ID）/ <uuid>（云端会话裸 UUID）
    _ROUTE_RE = re.compile(
        r"(captured session route|prepared local Work session route|canceled local Work session route)"
        r"\s+conversationId=(\S+)")
    _TPP_RE = re.compile(
        r"chatgpt_conversation_refetch_completed\b.*?conversationId=(\S+).*?statusAfter=(\S+)")

    def __init__(self):
        super().__init__()
        self.root = os.path.join(HOME, ".codex", "sessions")
        self._next_scan = 0.0
        self._rollouts = {}          # path -> 每个主会话 rollout 的增量解析状态（主会话可有多个窗口/会话并行）
        self._sub_cache = {}         # path -> 是否子会话 rollout（guardian_review / subagent）

        if os.environ.get("AGENTWATCH_HOME"):
            local = os.path.join(HOME, "AppData", "Local")
        else:
            local = os.environ.get("LOCALAPPDATA") or os.path.join(HOME, "AppData", "Local")
        self.log_base = os.path.join(local, "Codex", "Logs")
        self.catalog_path = os.path.join(HOME, ".codex", "sqlite", "codex.db")
        self._log_state = {}         # path -> {"off": int, "partial": bytes}
        self._log_files = []
        self._log_mtime = 0.0
        self._next_log_scan = 0.0
        self._next_cat = 0.0
        self._cat_loaded = False
        self._cat_seen = {}          # thread_id -> source_updated_at
        self._cat_titles = {}
        self._cat_latest = None      # (updated_at, tid, title)
        self._routes = {}            # 进行中的本地 Work 会话 route -> 开始时间
        self._route_last = {}        # route -> 最近一次活跃日志时间（用于过期判断）
        self._cancel_at = None
        self._cancel_route = None
        self._need_cat = False
        self._pending_done = None
        self._cloud_since = None

    # ---- 本地 Codex rollout ----
    _TS_IN_LINE = re.compile(r'"timestamp"\s*:\s*"([^"]+)"')

    def _is_subagent(self, path):
        """读首行 session_meta：parent_thread_id / source=subagent 即为子会话。
        桌面端自动审批（guardian_review）写的 rollout 更新更勤快，绝不能让它抢走主会话状态。"""
        hit = self._sub_cache.get(path)
        if hit is not None:
            return hit
        flag = False
        try:
            with open(path, "rb") as f:
                raw = f.readline(self.HEAD_BYTES)
            o = json.loads(raw.decode("utf-8", "ignore"))
            if isinstance(o, dict) and o.get("type") == "session_meta":
                pl = o.get("payload")
                if isinstance(pl, dict):
                    if pl.get("parent_thread_id"):
                        flag = True
                    src = pl.get("source")
                    if isinstance(src, dict) and "subagent" in src:
                        flag = True
                    elif isinstance(src, str) and "subagent" in src:
                        flag = True
        except Exception:
            pass
        self._sub_cache[path] = flag
        return flag

    def _scan(self, now):
        cands = []
        try:
            for root, dirs, files in os.walk(self.root):
                for f in files:
                    if not (f.startswith("rollout-") and f.endswith(".jsonl")):
                        continue
                    p = os.path.join(root, f)
                    try:
                        st = os.stat(p)
                    except OSError:
                        continue
                    if now - st.st_mtime > self.RECENT_WINDOW and p not in self._rollouts:
                        continue
                    cands.append((st.st_mtime, st.st_size, p))
        except OSError:
            pass
        cands.sort(reverse=True)
        keep = []
        for _mt, _sz, p in cands:
            if self._is_subagent(p):
                continue
            keep.append(p)
            if len(keep) >= self.RECENT:
                break
        self._rollouts = {p: self._rollouts.get(p) for p in keep}
        self._next_scan = now + self.SCAN_EVERY

    def _line_activity(self, line):
        m = self._TS_IN_LINE.search(line)
        if not m:
            return None
        return _iso_to_ts(m.group(1))

    def _event_of_line(self, line, default_ts):
        """返回 ("working"|"done", eid, ts, text) / ("subagent",) / None。"""
        if "event_msg" not in line and "codex-auto-review" not in line:
            return None
        try:
            o = json.loads(line)
        except Exception:
            return None
        if not isinstance(o, dict) or o.get("type") != "event_msg":
            if "codex-auto-review" in line:
                return ("subagent",)
            return None
        pl = o.get("payload")
        if not isinstance(pl, dict):
            return None
        pt = pl.get("type")
        ts = _iso_to_ts(o.get("timestamp") or "") or default_ts
        if pt == "task_started":
            att = pl.get("turn_attribution")
            trigger = att.get("turn_trigger") if isinstance(att, dict) else None
            if trigger == "guardian_review":
                return ("subagent",)
            return ("working", "start:%s" % (pl.get("turn_id") or ts), ts, "")
        if pt == "task_complete":
            return ("done", "done:%s" % (pl.get("turn_id") or ts), ts,
                    pl.get("last_agent_message") or "")
        if pt == "user_message":
            return ("working", "user:%s" % ts, ts, "")
        return None

    def _apply_event(self, rs, ev):
        if ev[0] == "subagent":
            rs["subagent"] = True
            return
        kind, eid, ts, text = ev
        rs["kind"] = kind
        rs["eid"] = eid
        rs["ts"] = ts
        rs["text"] = text

    def _apply_rollout_line(self, rs, line, default_ts):
        if not line or '"timestamp"' not in line:
            return
        act = self._line_activity(line)
        if act and (rs["activity"] is None or act > rs["activity"]):
            rs["activity"] = act
        ev = self._event_of_line(line, default_ts)
        if ev:
            self._apply_event(rs, ev)

    def _seed(self, path, st, now):
        """首次发现 rollout：从尾部向前回读，建立"最后一条生命周期事件 + 已读偏移"。"""
        rs = {"off": st.st_size, "partial": b"", "sig": (st.st_mtime_ns, st.st_size),
              "mtime": st.st_mtime, "changed": 0.0, "kind": None, "eid": None,
              "ts": None, "text": "", "activity": None, "subagent": False}
        pos = st.st_size
        scanned = 0
        pending = None   # 已找到的最新决定事件；若为 done，再往前确认它所属的 task_started 是否子会话
        try:
            with open(path, "rb") as f:
                while (pos > 0 and scanned < self.SEED_BYTES
                       and rs["kind"] is None and not rs["subagent"]):
                    step = min(self.SEED_CHUNK, pos)
                    start = pos - step
                    f.seek(start)
                    raw = f.read(step)
                    lines = raw.decode("utf-8", "ignore").splitlines()
                    if start > 0 and lines:
                        lines = lines[1:]
                    for line in reversed(lines):
                        act = self._line_activity(line)
                        if act and (rs["activity"] is None or act > rs["activity"]):
                            rs["activity"] = act
                        ev = self._event_of_line(line, st.st_mtime)
                        if not ev:
                            continue
                        if ev[0] == "subagent":
                            self._apply_event(rs, ev)
                            break
                        if pending is None:
                            pending = ev
                            if ev[0] == "working":
                                self._apply_event(rs, pending)
                                pending = None
                                break
                            # done：继续往前找 task_started 确认是否 guardian_review 子会话
                            continue
                        if ev[0] == "working" and ev[1].startswith("start:"):
                            self._apply_event(rs, pending)
                            pending = None
                            break
                    pos = start
                    scanned += step
                tail_start = max(0, st.st_size - self.TAIL_BYTES)
                f.seek(tail_start)
                tail = f.read(st.st_size - tail_start)
            nl = tail.rfind(b"\n")
            if nl >= 0:
                rs["partial"] = tail[nl + 1:]
            elif tail_start == 0:
                rs["partial"] = tail
        except OSError:
            pass
        if pending is not None and rs["kind"] is None and not rs["subagent"]:
            self._apply_event(rs, pending)
        # 首次建立时的"最近活动时间"不能取 now，否则启动前就异常中断的任务会被当成正在执行
        rs["changed"] = max(st.st_mtime, rs["activity"] or 0.0)
        return rs

    def _update_file(self, path, now):
        try:
            st = os.stat(path)
        except OSError:
            return None
        rs = self._rollouts.get(path)
        if rs is None:
            rs = self._seed(path, st, now)
            self._rollouts[path] = rs
        sig = (st.st_mtime_ns, st.st_size)
        rs["mtime"] = st.st_mtime
        if sig != rs["sig"]:
            rs["sig"] = sig
            rs["changed"] = now
            if st.st_size < rs["off"]:
                rs = self._seed(path, st, now)
                self._rollouts[path] = rs
            elif st.st_size > rs["off"]:
                try:
                    with open(path, "rb") as f:
                        f.seek(rs["off"])
                        raw = f.read(st.st_size - rs["off"])
                except OSError:
                    raw = b""
                rs["off"] = st.st_size
                parts = (rs["partial"] + raw).split(b"\n")
                rs["partial"] = parts.pop()
                for rawline in parts:
                    self._apply_rollout_line(rs, rawline.decode("utf-8", "ignore"), st.st_mtime)
        return rs

    @staticmethod
    def _activity_of(rs):
        return max(rs.get("activity") or 0.0, rs.get("mtime") or 0.0, rs.get("changed") or 0.0)

    # ---- 桌面端日志：本地 Work 会话路由的起止 ----
    def _log_dirs(self, now):
        out = []
        for t in (now, now - 86400):
            lt = time.localtime(t)
            out.append(os.path.join(self.log_base, "%04d" % lt.tm_year,
                                    "%02d" % lt.tm_mon, "%02d" % lt.tm_mday))
        return out

    def _refresh_log_files(self, now):
        self._next_log_scan = now + self.LOG_RESCAN
        found = []
        for d in self._log_dirs(now):
            try:
                with os.scandir(d) as it:
                    for e in it:
                        if not (e.name.startswith("codex-desktop-") and e.name.endswith(".log")):
                            continue
                        try:
                            st = e.stat()
                        except OSError:
                            continue
                        if now - st.st_mtime <= self.LOG_KEEP:
                            found.append((st.st_mtime, e.path))
            except OSError:
                continue
        found.sort()
        self._log_files = [p for _, p in found]
        if found:
            self._log_mtime = max(self._log_mtime, found[-1][0])
        keep = set(self._log_files)
        self._log_state = {k: v for k, v in self._log_state.items() if k in keep}

    @staticmethod
    def _line_ts(line, default):
        try:
            return _iso_to_ts(line[:24]) or default
        except Exception:
            return default

    def _route_end(self, key, now, init):
        if key not in self._routes:
            return
        self._routes.pop(key, None)
        self._route_last.pop(key, None)
        if not init and not self._routes:
            self._cancel_at = now
            self._cancel_route = key
            self._need_cat = True

    def _apply_log_line(self, line, now, init):
        if "session route" not in line and "chatgpt_conversation_refetch_completed" not in line:
            return
        m = self._ROUTE_RE.search(line)
        if m:
            what, rid = m.group(1), m.group(2)
            if what.startswith("canceled"):
                self._route_end(rid, now, init)
            elif what.startswith("prepared"):
                # 只有 prepared 才代表本地 Work 步骤开始执行；
                # captured 只是把会话绑定到窗口路由（切换会话/新建会话时也会出现），不能当成执行中
                ts = self._line_ts(line, now)
                self._routes[rid] = min(ts, self._routes.get(rid, ts))
                self._route_last[rid] = max(ts, self._route_last.get(rid, ts))
            return
        if "statusAfter=" in line:
            m2 = self._TPP_RE.search(line)
            if not m2:
                return
            key = "tpp:" + m2.group(1)
            if m2.group(2).startswith("active"):
                ts = self._line_ts(line, now)
                self._routes.setdefault(key, ts)
                self._route_last[key] = ts
            else:
                self._route_end(key, now, init)

    def _read_logs(self, now):
        if now >= self._next_log_scan or not self._log_files:
            self._refresh_log_files(now)
        for path in self._log_files:
            stt = self._log_state.get(path)
            try:
                st = os.stat(path)
            except OSError:
                continue
            if stt is None:
                # 首次发现：回读尾部，重建此刻仍在进行中的会话
                size = st.st_size
                start = max(0, size - self.LOG_TAIL)
                try:
                    with open(path, "rb") as f:
                        f.seek(start)
                        chunk = f.read(size - start)
                except OSError:
                    continue
                self._log_state[path] = {"off": size, "partial": b""}
                self._log_mtime = max(self._log_mtime, st.st_mtime)
                lines = chunk.split(b"\n")
                if start > 0:
                    lines = lines[1:]
                for raw in lines:
                    if 20 <= len(raw) <= 8192:
                        self._apply_log_line(raw.decode("utf-8", "ignore"), now, True)
                continue
            if st.st_size < stt["off"]:
                self._log_state.pop(path, None)
                continue
            if st.st_size > stt["off"]:
                try:
                    with open(path, "rb") as f:
                        f.seek(stt["off"])
                        chunk = f.read(st.st_size - stt["off"])
                except OSError:
                    continue
                stt["off"] = st.st_size
                self._log_mtime = max(self._log_mtime, st.st_mtime)
                chunk = stt["partial"] + chunk
                parts = chunk.split(b"\n")
                stt["partial"] = parts.pop()
                for raw in parts:
                    if 20 <= len(raw) <= 8192:
                        self._apply_log_line(raw.decode("utf-8", "ignore"), now, False)

    # ---- 会话目录：完成时刷新 source_updated_at 与标题 ----
    def _read_catalog(self):
        path = self.catalog_path
        if not os.path.exists(path):
            return None
        try:
            uri = "file:%s?mode=ro" % path.replace("\\", "/").replace("?", "%3f").replace("#", "%23")
            con = sqlite3.connect(uri, uri=True, timeout=0.05)
            try:
                return con.execute(
                    "select thread_id, display_title, source_updated_at from local_thread_catalog "
                    "where source_kind='chatgpt' order by source_updated_at desc limit 10").fetchall()
            finally:
                con.close()
        except Exception:
            return None

    def _poll_catalog(self, now, force=False):
        if not force and now < self._next_cat:
            return None
        self._next_cat = now + self.CATALOG_EVERY
        rows = self._read_catalog()
        if rows is None:
            return None
        first = not self._cat_loaded
        cand = None
        for tid, title, upd in rows:
            if not isinstance(upd, (int, float)):
                continue
            t = clean_summary(title or "")
            if t:
                self._cat_titles[tid] = t
            prev = self._cat_seen.get(tid)
            if prev is None:
                self._cat_seen[tid] = upd
                changed = not first
            elif upd > prev + 0.001:
                self._cat_seen[tid] = upd
                changed = True
            else:
                changed = False
            if self._cat_latest is None or upd >= self._cat_latest[0]:
                self._cat_latest = (upd, tid, t)
            if changed and (now - upd) <= self.FRESH_DONE and upd <= now + 120:
                if cand is None or upd > cand[0]:
                    cand = (upd, tid, t)
        self._cat_loaded = True
        if first and self._cat_latest and not self.last_summary:
            # 启动基线：只把最近一次会话标题当作历史摘要展示，不通知
            self.last_summary = self._cat_latest[2] or self.last_summary
        if cand:
            upd, tid, t = cand
            eid = "gpt:%s:%d" % (tid, int(round(upd * 1000)))
            return (upd, eid, t or "已完成回复")
        return None

    def _poll_cloud(self, now):
        self._read_logs(now)
        if self._routes:
            stale = [k for k, ts in self._routes.items()
                     if now - self._route_last.get(k, ts) > self.STALE_ROUTE
                     or now - self._log_mtime > self.STALE_ROUTE]
            for k in stale:
                self._routes.pop(k, None)
                self._route_last.pop(k, None)
        cand = self._poll_catalog(now, force=(self._need_cat or self._cancel_at is not None))
        self._need_cat = False
        if cand:
            upd, eid, summary = cand
            since_hint = min(self._routes.values()) if self._routes else self._cloud_since
            if self._routes:
                # 目录已刷新但会话路由还没结束（通常就几秒）：先挂起，等路由收尾再报
                self._pending_done = (upd, eid, summary, since_hint)
                self._cancel_at = None
                return {"working": since_hint, "note": "收尾中"}
            self._pending_done = None
            self._cancel_at = None
            self._cancel_route = None
            return {"done": (upd, eid, summary, since_hint)}
        if self._routes:
            since = min(self._routes.values())
            self._cloud_since = since
            self._cancel_at = None
            return {"working": since, "note": "收尾中" if self._pending_done else "处理中"}
        if self._pending_done is not None:
            pd = self._pending_done
            self._pending_done = None
            self._cancel_at = None
            self._cancel_route = None
            return {"done": (pd[0], pd[1], pd[2], pd[3])}
        if self._cancel_at is not None:
            # 这一轮可能已经由 catalog 更新上报过完成
            if self._cat_latest:
                upd, tid, _t = self._cat_latest
                done_eid = "gpt:%s:%d" % (tid, int(round(upd * 1000)))
                if self.last_event_id == done_eid and abs(self._cancel_at - upd) <= self.CANCEL_GRACE + 1.0:
                    self._cancel_at = None
                    self._cancel_route = None
                    return None
            if now - self._cancel_at <= self.CANCEL_GRACE:
                return {"working": self._cloud_since or self._cancel_at, "note": "收尾中"}
            cancel_ts = self._cancel_at
            rid = self._cancel_route
            self._cancel_at = None
            self._cancel_route = None
            title = self._cat_latest[2] if self._cat_latest else ""
            return {"done": (cancel_ts or now, "gpt:route:%s" % rid,
                             title or "已完成回复", self._cloud_since)}
        self._cloud_since = None
        return None

    # ---- 本地 Codex rollout ----
    def _poll_rollout(self, now):
        if now >= self._next_scan or not self._rollouts:
            self._scan(now)
        working = None      # (最近活动时间, since)
        fresh_done = None   # (ts, eid, text)
        stale_done = None   # (ts, eid, text)
        stale_work = False
        for path in list(self._rollouts.keys()):
            rs = self._update_file(path, now)
            if not rs or rs.get("subagent") or not rs.get("kind"):
                continue
            ts = rs.get("ts") or rs.get("mtime") or now
            act = self._activity_of(rs)
            if rs["kind"] == "working":
                if now - act > self.STALE_WORKING:
                    stale_work = True
                    continue
                since = ts if (ts and now - ts < 6 * 3600) else act
                if working is None or act > working[0]:
                    working = (act, since)
            else:
                item = (ts, rs["eid"], rs["text"])
                if (now - ts) <= 20:
                    if fresh_done is None or ts > fresh_done[0]:
                        fresh_done = item
                elif stale_done is None or ts > stale_done[0]:
                    stale_done = item
        if fresh_done:
            ts, eid, text = fresh_done
            return {"done": (ts, eid, clean_summary(text), self.working_since)}
        if working:
            return {"working": working[1], "note": "处理中"}
        if stale_done:
            ts, eid, text = stale_done
            return {"stale_done": (eid, clean_summary(text), ts)}
        if stale_work:
            return {"idle_note": "上次会话未正常收尾"}
        return None

    def _poll(self, now, proc):
        events = []
        running, _, _ = self._cpu_of(proc, self.proc_names)
        if not running:
            self._off()
            self._routes.clear()
            self._route_last.clear()
            self._cancel_at = None
            self._cancel_route = None
            self._pending_done = None
            self._cloud_since = None
            return self.out(), events

        roll = self._poll_rollout(now)
        cloud = self._poll_cloud(now)

        # 1) 完成事件：两路取更新的那一个
        done = None
        if roll and roll.get("done"):
            done = roll["done"]
        if cloud and cloud.get("done"):
            if done is None or cloud["done"][0] >= done[0]:
                done = cloud["done"]
        if done:
            ts, eid, summary, since_hint = done
            if (now - ts) <= 20:
                self._done(now, eid, summary, events, msg_time=ts, since_hint=since_hint)
            else:
                self.last_event_id = eid
                self.last_summary = summary or self.last_summary
                self.state = "idle"
                self.done_at = ts
                self.working_since = None
                self.note = ""
            return self.out(), events

        # 2) 进行中
        since, note = None, ""
        if roll and roll.get("working"):
            since, note = roll["working"], roll.get("note") or "处理中"
        if cloud and cloud.get("working"):
            cs = cloud["working"]
            since = min(since, cs) if since else cs
            if not (roll and roll.get("working")):
                note = cloud.get("note") or note
        if since:
            self._working(now, since)
            self.note = note
            return self.out(), events

        # 3) 历史摘要与状态保持
        if roll and roll.get("stale_done") and self.state != "done":
            _eid, summary, ts = roll["stale_done"]
            # 云端会话有更新的记录时，不让旧的本地 rollout 摘要盖掉它
            if self._cat_latest is None or ts >= self._cat_latest[0]:
                if summary:
                    self.last_summary = summary
                self.done_at = ts
        if self.state == "done" and self.done_at and (now - self.done_at) <= self.DONE_HOLD:
            return self.out(), events
        idle_note = (roll or {}).get("idle_note", "")
        self._idle(now, idle_note)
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
    STALE_WORKING = 300.0       # 普通执行事件这么久没更新且 CPU 低 -> 不再算执行中
    STALE_DELEGATE = 6 * 3600.0 # 子智能体可能长时间执行，等待回报的超时单独放宽
    STALE_TEXT = 180.0          # 文本完成后超过这么久才被看到 -> 只作历史展示，不弹通知
    CANDIDATES = 12             # mtime 候选 + 已跟踪会话，避免非会话 kblob 挤掉活跃会话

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

    @staticmethod
    def _pending_delegation(entries, before):
        """找当前轮次里尚未收到 fromAgent 回报的委派。

        before 是扫描上限（不含）。真实用户的新消息开启新一轮；子智能体的
        role=user + fromAgent 回报不会切断本轮。只匹配同一个 toAgent/fromAgent，
        避免其它会话或旧子会话的状态盖住主会话。
        """
        start = 0
        for i in range(before - 1, -1, -1):
            e = entries[i]
            if (isinstance(e, dict) and e.get("kind") == "message"
                    and e.get("role") == "user" and not isinstance(e.get("fromAgent"), dict)):
                start = i + 1
                break
        for i in range(before - 1, start - 1, -1):
            e = entries[i]
            if not isinstance(e, dict) or e.get("kind") != "message":
                continue
            if not str(e.get("id") or "").startswith("agent-outbound-"):
                continue
            target_obj = e.get("toAgent")
            if e.get("role") != "assistant" or not isinstance(target_obj, dict):
                continue
            content = str(e.get("content") or "").lstrip()
            if content.startswith(("监督回报：", "监督回报:")):
                continue  # 自动监督流水不是等待主智能体执行的委派
            targets = {v for v in (target_obj.get("id"), target_obj.get("name")) if v}
            if not targets:
                continue
            matched = False
            for e2 in entries[i + 1:]:
                if not isinstance(e2, dict) or e2.get("kind") != "message" or e2.get("role") != "user":
                    continue
                source = e2.get("fromAgent")
                if not isinstance(source, dict):
                    continue
                sources = {v for v in (source.get("id"), source.get("name")) if v}
                if targets & sources:
                    matched = True
                    break
            if not matched:
                return e, target_obj.get("name") or target_obj.get("id") or "子智能体"
        return None

    def _parse_file(self, path):
        """返回 (last_activity_ts, decisive) 或 None。decisive = (kind, id, ts, text)。"""
        try:
            with open(path, "rb") as f:
                raw = f.read()
            if path.lower().endswith(".kblob"):
                # 1.15.x：首行是 JSON 字符串存储 key，第二行起才是正文。
                key_raw, sep, raw = raw.partition(b"\n")
                if not sep:
                    return None
                try:
                    storage_key = json.loads(key_raw.decode("utf-8-sig", "ignore").strip())
                except Exception:
                    storage_key = key_raw.decode("utf-8-sig", "ignore").strip().strip('"')
                if (not isinstance(storage_key, str)
                        or ".transcript.replicas." not in storage_key):
                    return None  # roster / selection / usage 等不是会话
            o = json.loads(raw.decode("utf-8-sig", "ignore"))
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

        # 从后往前找决定性的条目；中间说明前若还有未回报委派，优先保持执行中。
        for i in range(len(entries) - 1, max(-1, len(entries) - 13), -1):
            e = entries[i]
            if not isinstance(e, dict):
                continue
            k = e.get("kind")
            ts = e.get("timestampMs")
            ts = ts / 1000.0 if isinstance(ts, (int, float)) else last_ts
            if k == "message":
                role = e.get("role")
                if role == "user":
                    kind = "agent_reply" if isinstance(e.get("fromAgent"), dict) else "working"
                    return last_ts, (kind, e.get("id"), ts, None)
                if role == "assistant" and e.get("isStreaming"):
                    return last_ts, ("working", e.get("id"), ts, None)
                if str(e.get("id") or "").startswith("agent-outbound-"):
                    pending = self._pending_delegation(entries, i + 1)
                    if pending and pending[0] is e:
                        return last_ts, ("delegating", e.get("id"), ts, pending[1])
                continue
            if k == "user-attachment":
                return last_ts, ("working", e.get("id"), ts, None)
            if k == "send-message":
                m = e.get("message") or {}
                mtype = m.get("type")
                if mtype == "text":
                    pending = self._pending_delegation(entries, i)
                    if pending:
                        outbound, target = pending
                        ots = outbound.get("timestampMs")
                        ots = ots / 1000.0 if isinstance(ots, (int, float)) else ts
                        return last_ts, ("delegating", outbound.get("id"), ots, target)
                    return last_ts, ("assistant_text", e.get("id"), ts, m.get("content") or "")
                if mtype in ("user-form", "widget"):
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
                    if not e.name.lower().endswith((".blob", ".kblob")):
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
        # 除了 mtime 候选，继续检查缓存中的活跃会话；非会话 kblob 后台刷新时
        # 不应把正在执行、但 mtime 稍旧的主会话挤出观察窗口。
        paths = [c[1] for c in cands[: self.CANDIDATES]]
        paths.extend(p for p in self._blob_cache if p not in paths)
        cby_path = {c[1]: c for c in cands}
        best = None  # (last_ts, path, decisive)
        new_cache = {}
        for path in paths:
            c = cby_path.get(path)
            hit = self._blob_cache.get(path)
            if c:
                ck = (c[2], c[3])
            elif hit and now - hit[1] <= 24 * 3600:
                ck = hit[0]  # 文件仍在缓存且条目新鲜，本轮未被 scandir 选中
            else:
                continue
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

        if kind in ("working", "delegating", "agent_reply"):
            stale_after = self.STALE_DELEGATE if kind == "delegating" else self.STALE_WORKING
            if age_decisive > stale_after and self._cpu_ema < self.CPU_LOW:
                self._idle(now, "上次任务已结束")
                self._turn_since = None
            else:
                event_since = ts if (ts and 0 <= age_decisive < 6 * 3600) else last_ts
                # 委派与回报属于同一轮，不把计时起点重置到中间事件。
                since = (self._turn_since or event_since) if kind != "working" else event_since
                self._working(now, since)
                self._turn_since = since
                if kind == "delegating":
                    target = clean_summary(text, limit=24) or "子智能体"
                    self.note = "等待 @%s 回报" % target
                elif kind == "agent_reply":
                    self.note = "子智能体已回报，整理结果中"
                else:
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


# --------------------------------------------------------------------------
# Google Antigravity（Antigravity Hub）
# --------------------------------------------------------------------------


class AntigravityProvider(BaseProvider):
    """Google Antigravity 桌面端。

    本地状态：`~/.gemini/antigravity/conversation_summaries.db` 表 `conversation_summaries`
    每轮对话一行，`status` 取值为 CASCADE_RUN_STATUS_*：RUNNING/BUSY/CANCELING 表示执行中，
    回到 IDLE 且 not_fully_idle=0 才算本轮完成——等待后台任务/子智能体时 status 可能是 IDLE，
    但 not_fully_idle=1（界面显示 "N task running"），仍须保持执行中；
    `last_user_input_time` 标识轮次，`last_modified_time` 为最后更新时刻。
    完成的回复正文在 `brain/<conversation_id>/.system_generated/logs/transcript.jsonl` 的
    最后一条 PLANNER_RESPONSE（无 tool_calls）里，取不到时退回会话标题。
    """

    key = "antigravity"
    name = "Antigravity"
    proc_names = ("antigravity",)
    accent = "#FF9E64"

    POLL_EVERY = 0.5
    FRESH_DONE = 30.0         # 完成事件超过这么久就不弹通知
    DONE_HOLD = 20.0
    STALE_WORKING = 1800.0    # status 一直停在 RUNNING/BUSY 却长时间无更新 -> 回落空闲
    STALE_NOT_IDLE = 6 * 3600.0  # status=IDLE 但 not_fully_idle=1（后台任务/子智能体仍在跑）的兜底上限

    WORKING_STATUS = (
        "CASCADE_RUN_STATUS_RUNNING",
        "CASCADE_RUN_STATUS_BUSY",
        "CASCADE_RUN_STATUS_CANCELING",
        "CASCADE_RUN_STATUS_PENDING",
    )

    def __init__(self):
        super().__init__()
        self.base = os.path.join(HOME, ".gemini", "antigravity")
        self.db_path = os.path.join(self.base, "conversation_summaries.db")
        self.brain_dir = os.path.join(self.base, "brain")
        self._next = 0.0
        self._loaded = False      # 是否已用成功的首次读取建立基线
        self._seen = {}           # conversation_id -> 轮次签名（last_user_input_time）
        self._active = None       # {"cid", "sig", "since", "lmt"}

    def _read_rows(self):
        if not os.path.exists(self.db_path):
            return None
        try:
            uri = "file:%s?mode=ro" % self.db_path.replace("\\", "/").replace("?", "%3f").replace("#", "%23")
            con = sqlite3.connect(uri, uri=True, timeout=0.05)
            try:
                rows = con.execute(
                    "select conversation_id, title, preview, step_count, last_modified_time, status, "
                    "not_fully_idle, last_user_input_time from conversation_summaries "
                    "order by last_modified_time desc limit 30").fetchall()
            finally:
                con.close()
        except Exception:
            return None
        out = []
        for cid, title, preview, steps, lmt, status, nfi, lui in rows:
            lmt_ts = _iso_to_ts(lmt or "")
            if not cid or not lmt_ts or lmt_ts <= 0:
                continue
            st = (status or "").upper()
            st_working = st in self.WORKING_STATUS
            out.append({
                "cid": cid,
                "title": clean_summary(title or ""),
                "preview": clean_summary(preview or ""),
                "steps": steps or 0,
                "lmt": lmt_ts,
                "lui": _iso_to_ts(lui or "") or 0.0,
                "status": st,
                "status_working": st_working,
                # 后台任务/子智能体还在跑时，主状态可能已是 IDLE 但 not_fully_idle=1；
                # Antigravity 界面仍显示 "N task running"，这里也要算执行中
                "nfi": bool(nfi),
                "working": st_working or bool(nfi),
            })
        return out

    @staticmethod
    def _sig(r):
        return r["lui"] if r["lui"] > 0 else r["lmt"]

    def _final_text(self, cid):
        """会话最后一轮助手回复的正文（清洗后一行）。"""
        p = os.path.join(self.brain_dir, cid, ".system_generated", "logs", "transcript.jsonl")
        if not os.path.exists(p):
            return ""
        text = _read_tail(p, 96 * 1024)
        for o in _iter_json_lines_back(text, 80):
            if o.get("source") != "MODEL" or o.get("type") != "PLANNER_RESPONSE":
                continue
            if o.get("tool_calls"):
                continue
            s = clean_summary(o.get("content") or "")
            if s:
                return s
        return ""

    def _summary_for(self, row):
        s = self._final_text(row["cid"]) if row else ""
        if s:
            return s
        if row:
            return row["title"] or row["preview"] or "已完成回复"
        return "已完成回复"

    def _poll(self, now, proc):
        events = []
        running, _, _ = self._cpu_of(proc, self.proc_names)
        if not running:
            self._off()
            self._loaded = False
            self._seen.clear()
            self._active = None
            self._next = 0.0
            return self.out(), events
        if now < self._next:
            return self.out(), events
        self._next = now + self.POLL_EVERY
        rows = self._read_rows()
        if rows is None:
            # 读不到数据库（应用刚启动 / 文件被锁）：若此前从未读到过就当空闲，否则维持现状
            if not self._loaded and self.state == "off":
                self._idle(now)
            return self.out(), events

        # ---- 基线：只记录现场，不产生通知 ----
        if not self._loaded:
            self._loaded = True
            for r in rows:
                self._seen[r["cid"]] = self._sig(r)
            work = [r for r in rows if r["working"]]
            if work:
                w = max(work, key=lambda r: r["lmt"])
                self._active = {"cid": w["cid"], "sig": self._sig(w),
                                "since": w["lui"] or w["lmt"], "lmt": w["lmt"]}
                self._working(now, self._active["since"])
                self.note = "处理中" if w["steps"] <= 1 else "执行中"
                return self.out(), events
            top = rows[0]
            if not self.last_summary:
                self.last_summary = top["title"] or top["preview"] or ""
            self._idle(now)
            return self.out(), events

        work = [r for r in rows if r["working"]]
        working_row = max(work, key=lambda r: r["lmt"]) if work else None
        done = None

        # ---- 跟踪中的这一轮是否结束 ----
        if self._active is not None:
            a = self._active
            still = (working_row is not None and working_row["cid"] == a["cid"]
                     and self._sig(working_row) == a["sig"])
            if still:
                a["lmt"] = working_row["lmt"]
                limit = self.STALE_WORKING if working_row["status_working"] else self.STALE_NOT_IDLE
                if now - working_row["lmt"] > limit:
                    self._active = None
                    self._idle(now, "上次会话未正常收尾")
                    return self.out(), events
            else:
                arow = next((r for r in rows if r["cid"] == a["cid"]), None)
                self._active = None
                if arow is not None:
                    ts = min(arow["lmt"], now) if arow["lmt"] else now
                    eid = "ag:%s:%s" % (arow["cid"], self._sig(arow))
                    done = (ts, eid, self._summary_for(arow), a["since"])
                    self._seen[arow["cid"]] = self._sig(arow)
                else:
                    self._seen.pop(a["cid"], None)

        if done is not None:
            ts, eid, summary, since_hint = done
            if (now - ts) <= self.FRESH_DONE:
                self._done(now, eid, summary, events, msg_time=ts, since_hint=since_hint)
            else:
                self.last_event_id = eid
                self.last_summary = summary or self.last_summary
                self.state = "idle"
                self.done_at = ts
                self.working_since = None
                self.note = ""

        # ---- 正在执行的会话 ----
        if working_row is not None:
            w = working_row
            if not (self._active and self._active["cid"] == w["cid"]):
                self._active = {"cid": w["cid"], "sig": self._sig(w),
                                "since": w["lui"] or w["lmt"], "lmt": w["lmt"]}
            self._seen[w["cid"]] = self._sig(w)
            self._working(now, self._active["since"])
            self.note = "处理中" if w["steps"] <= 1 else "执行中"
            return self.out(), events
        if done is not None and events:
            return self.out(), events

        # ---- 两次轮询之间就结束的一轮：轮次签名变了且最后更新很新 ----
        cand = None
        for r in rows[:10]:
            s = self._sig(r)
            prev = self._seen.get(r["cid"])
            if prev == s:
                continue
            self._seen[r["cid"]] = s
            if r["working"] or r["steps"] < 2:
                continue
            if (now - r["lmt"]) <= self.FRESH_DONE:
                if cand is None or r["lmt"] > cand[0]:
                    eid = "ag:%s:%s" % (r["cid"], s)
                    cand = (r["lmt"], eid, self._summary_for(r), r["lui"] if r["lui"] > 0 else r["lmt"])
        if cand is not None:
            ts, eid, summary, since_hint = cand
            self._done(now, eid, summary, events, msg_time=ts, since_hint=since_hint)
            return self.out(), events

        # ---- 空闲 / 完成态保持 ----
        if self.state == "done" and self.done_at and (now - self.done_at) <= self.DONE_HOLD:
            return self.out(), events
        if rows and not self.last_summary:
            self.last_summary = rows[0]["title"] or rows[0]["preview"] or ""
        self._idle(now)
        return self.out(), events


# --------------------------------------------------------------------------
# Google Gemini 桌面端
# --------------------------------------------------------------------------


class GeminiProvider(BaseProvider):
    """Google Gemini 桌面端（Electron 封装 gemini.google.com，进程名 Gemini.exe）。

    本地状态：`%LOCALAPPDATA%/Google/Gemini/logs/gemini.log` 里主进程记录的
    turn_lifecycle 行（网页通过 IPC `gemini:notify-turn-lifecycle` 上报，只有两个相位）：
      [turn_lifecycle] Received a web turn-lifecycle emit; phase and clientTools: start false
      [turn_lifecycle] Received a web turn-lifecycle emit; phase and clientTools: complete false
    行首时间戳为 UTC（形如 2026-12-22T05:36:43.619Z）。桌面端每次启动会把 gemini.log
    轮转为 gemini.log.1 并新建 gemini.log，文件被截断/替换时按新文件重建基线。
    日志只带相位、不带会话标题和回复正文，完成摘要用固定文案。
    """

    key = "gemini"
    name = "Gemini"
    proc_names = ("gemini",)
    accent = "#8AB4F8"

    TAIL_BYTES = 256 * 1024
    FRESH_DONE = 30.0
    DONE_HOLD = 20.0
    STALE_WORKING = 1800.0

    DONE_SUMMARY = "本轮回复已完成"

    _TS_RE = re.compile(r"^\[([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.]+Z)\]")
    _TURN_RE = re.compile(r"\[turn_lifecycle\][^\r\n]*phase and clientTools:\s*(start|complete)\b")

    def __init__(self):
        super().__init__()
        if os.environ.get("AGENTWATCH_HOME"):
            local = os.path.join(HOME, "AppData", "Local")
        else:
            local = os.environ.get("LOCALAPPDATA") or os.path.join(HOME, "AppData", "Local")
        self.log_path = os.path.join(local, "Google", "Gemini", "logs", "gemini.log")
        self._pos = None          # 已读到的文件偏移（None = 尚未建立基线）
        self._partial = b""
        self._since = None        # 当前这一轮的开始时间（epoch 秒）
        self._turn_seq = 0

    def _parse_line(self, line):
        if "turn_lifecycle" not in line:
            return None
        m = self._TURN_RE.search(line)
        if not m:
            return None
        ts = None
        mt = self._TS_RE.match(line)
        if mt:
            ts = _iso_to_ts(mt.group(1))
        return m.group(1), ts

    def _baseline(self, size):
        """首次读取 / 文件被轮转替换：回读尾部，重建「此刻是否在跑」，只建基线不通知。"""
        start = max(0, size - self.TAIL_BYTES)
        try:
            with open(self.log_path, "rb") as f:
                f.seek(start)
                chunk = f.read(size - start)
        except OSError:
            self._pos = None
            return None
        idx = chunk.rfind(b"\n")
        if idx < 0:
            self._pos = start
            self._partial = chunk
            return None
        raw_lines = chunk[:idx].split(b"\n")
        if start > 0:
            raw_lines = raw_lines[1:]       # 第一行可能被截断
        self._pos = start + idx + 1
        self._partial = b""
        since = None
        for raw in raw_lines:
            p = self._parse_line(raw.decode("utf-8", "ignore"))
            if not p:
                continue
            phase, ts = p
            if phase == "start":
                if since is None:
                    since = ts
            else:
                since = None
        self._since = since
        return since

    def _poll(self, now, proc):
        events = []
        running, _, _ = self._cpu_of(proc, self.proc_names)
        if not running:
            self._off()
            self._pos = None
            self._partial = b""
            self._since = None
            return self.out(), events
        try:
            st = os.stat(self.log_path)
        except OSError:
            if self.state != "working":
                if self.state == "done" and self.done_at and (now - self.done_at) <= self.DONE_HOLD:
                    return self.out(), events
                self._idle(now)
            return self.out(), events

        if self._pos is None:
            since = self._baseline(st.st_size)
            if since is not None:
                self._working(now, min(since, now))
                self.note = "处理中"
            elif self.state == "off":
                self._idle(now)
            return self.out(), events

        if st.st_size < self._pos:
            # 日志被轮转/截断（桌面端每次启动新建 gemini.log）：重建基线
            was = self._since if self.state == "working" else None
            since = self._baseline(st.st_size)
            if since is not None:
                self._working(now, min(since, now))
                self.note = "处理中"
            elif was is not None:
                self._turn_seq += 1
                eid = "gm:rot:%d:%d" % (int(now), self._turn_seq)
                self._done(now, eid, self.DONE_SUMMARY, events, msg_time=now, since_hint=was)
            return self.out(), events

        if st.st_size > self._pos:
            try:
                with open(self.log_path, "rb") as f:
                    f.seek(self._pos)
                    chunk = f.read(st.st_size - self._pos)
            except OSError:
                chunk = b""
            if chunk:
                self._pos += len(chunk)
                chunk = self._partial + chunk
                parts = chunk.split(b"\n")
                self._partial = parts.pop()
                for raw in parts:
                    p = self._parse_line(raw.decode("utf-8", "ignore"))
                    if not p:
                        continue
                    phase, ts = p
                    ts = ts or now
                    if phase == "start":
                        if self._since is None:
                            self._since = ts
                            self._turn_seq += 1
                        self._working(now, ts)
                        self.note = "处理中"
                    else:
                        since = self._since
                        self._since = None
                        if since is None:
                            continue
                        if (now - ts) <= self.FRESH_DONE:
                            eid = "gm:%d:%d" % (int(round(ts * 1000)), self._turn_seq)
                            self._done(now, eid, self.DONE_SUMMARY, events, msg_time=ts, since_hint=since)
                        else:
                            self.last_event_id = "gm:%d:%d" % (int(round(ts * 1000)), self._turn_seq)
                            self.last_summary = self.DONE_SUMMARY
                            self.state = "idle"
                            self.done_at = ts
                            self.working_since = None
                            self.note = ""

        if self.state == "working":
            if self._since is not None and now - self._since > self.STALE_WORKING:
                self._since = None
                self._idle(now, "上次会话未正常收尾")
            else:
                self.note = "处理中"
            return self.out(), events
        if self.state == "done" and self.done_at and (now - self.done_at) <= self.DONE_HOLD:
            return self.out(), events
        self._idle(now)
        return self.out(), events


def build_providers():
    return [WorkBuddyProvider(), CodexProvider(), GrokProvider(),
            AntigravityProvider(), GeminiProvider(), CursorProvider()]
