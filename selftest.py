# -*- coding: utf-8 -*-
"""离线自检：用临时 HOME 里合成的会话文件驱动 providers，验证状态迁移与完成事件。

运行：py selftest.py
"""
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time

FAKE = tempfile.mkdtemp(prefix="agentwatch_home_")
os.environ["AGENTWATCH_HOME"] = FAKE
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import providers as P  # noqa: E402


def w(path, obj, mode="w"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, mode, encoding="utf-8") as f:
        f.write(obj)


def jl(path, objs, mode="w"):
    w(path, "".join(json.dumps(o, ensure_ascii=False) + "\n" for o in objs), mode)


def touch_time(path, t):
    os.utime(path, (t, t))


now = time.time()
ok = True


def check(cond, msg):
    global ok
    print(("  PASS " if cond else "  FAIL ") + msg)
    if not cond:
        ok = False


# ------------------------------------------------------------------ WorkBuddy
print("[WorkBuddy]")
wb = P.WorkBuddyProvider()
wb.root = os.path.join(FAKE, "wb")
sess = os.path.join(wb.root, "proj-1", "sess-1.jsonl")
proc_on = {"workbuddy-app": {"pids": [1], "cpu": 0.0}}


def msg(eid, t, role, text, status=None):
    o = {"id": eid, "timestamp": int(t * 1000), "type": "message", "role": role,
         "content": [{"type": "output_text" if role == "assistant" else "input_text", "text": text}]}
    if status:
        o["status"] = status
    return o


t0 = now
# 历史第一轮：以 acp-terminal-state / context-usage 收尾
jl(sess, [
    msg("u0", t0 - 100, "user", "旧问题"),
    msg("a0", t0 - 95, "assistant", "## 旧结论\n已完成旧任务", "completed"),
    {"id": "acp0", "timestamp": int((t0 - 94.9) * 1000), "type": "acp-terminal-state"},
    {"id": "cu0", "timestamp": int((t0 - 94.8) * 1000), "type": "context-usage"},
])
touch_time(sess, t0 - 94.8)
wb2 = P.WorkBuddyProvider(); wb2.root = wb.root          # 基线实例
st, ev = wb2.poll(t0, proc_on)
check(st["state"] == "idle" and not ev and "旧结论" in st["summary"], "启动基线：历史完成不通知，只展示摘要")

st, ev = wb.poll(t0, proc_on)
check(st["state"] == "idle" and not ev, "基线 poll -> idle")

# 第二轮：用户消息
t1 = t0 + 1
jl(sess, [msg("u1", t1, "user", "帮我写个报告")], "a")
touch_time(sess, t1)
st, ev = wb.poll(t1 + 0.4, proc_on)
check(st["state"] == "working" and not ev and st["note"] == "已收到指令", "user 消息 -> working / 已收到指令")

# 中途说明性消息（没有收尾事件）：即便过去很久也不能算完成
t2 = t1 + 5
jl(sess, [msg("a_step", t2, "assistant", "我先查一下资料。", "completed")], "a")
touch_time(sess, t2)
st, ev = wb.poll(t2 + 0.3, proc_on)
check(st["state"] == "working" and not ev and st["note"] == "思考中", "中途说明消息 -> 仍 working / 思考中")
st, ev = wb.poll(t2 + 14, proc_on)
check(st["state"] == "working" and not ev, "中途说明后沉默 14s 也不误报完成")

# 工具调用
jl(sess, [{"id": "fc1", "timestamp": int((t2 + 14.2) * 1000), "type": "function_call", "name": "Bash"}], "a")
touch_time(sess, t2 + 14.2)
st, ev = wb.poll(t2 + 14.5, proc_on)
check(st["state"] == "working" and not ev and st["note"] == "调用工具中", "function_call -> working / 调用工具中")

# 最终回答 + 收尾事件
t3 = t2 + 20
jl(sess, [
    msg("a_final", t3, "assistant", "## 结论\n**已完成** 报告，包含 3 个部分。", "completed"),
    {"id": "acp1", "timestamp": int((t3 + 0.05) * 1000), "type": "acp-terminal-state"},
    {"id": "cu1", "timestamp": int((t3 + 0.1) * 1000), "type": "context-usage"},
], "a")
touch_time(sess, t3 + 0.1)
st, ev = wb.poll(t3 + 0.4, proc_on)
check(st["state"] == "done" and len(ev) == 1, "最终回答 + 收尾事件 -> done 且发出 1 个事件")
if ev:
    check(ev[0]["app"] == "WorkBuddy" and "已完成 报告" in ev[0]["summary"], "摘要已清洗 Markdown: %r" % ev[0]["summary"])
    check(ev[0]["duration"] is not None and 24 < ev[0]["duration"] < 27, "耗时从本轮 user 消息算起: %.2f" % ev[0]["duration"])
st, ev = wb.poll(t3 + 1, proc_on)
check(st["state"] == "done" and not ev, "同一完成事件不重复通知")

# 进程退出
st, ev = wb.poll(t3 + 2, {})
check(st["state"] == "off" and not ev, "进程消失 -> off")

# 旧版会话（无收尾事件）：防抖兜底
print("[WorkBuddy legacy]")
wb3 = P.WorkBuddyProvider()
wb3.root = os.path.join(FAKE, "wb_legacy")
sess3 = os.path.join(wb3.root, "p", "s.jsonl")
tl = t0
jl(sess3, [msg("lu1", tl, "user", "旧格式问题")])
touch_time(sess3, tl)
st, _ = wb3.poll(tl + 0.3, proc_on)
check(st["state"] == "working", "legacy: user -> working")
jl(sess3, [msg("la1", tl + 3, "assistant", "旧格式最终回答", "completed")], "a")
touch_time(sess3, tl + 3)
st, ev = wb3.poll(tl + 3.5, proc_on)
check(st["state"] == "working" and not ev, "legacy: 防抖窗口内仍 working")
st, ev = wb3.poll(tl + 3 + wb3.DEBOUNCE + 0.3, proc_on)
check(st["state"] == "done" and len(ev) == 1 and "旧格式最终回答" in ev[0]["summary"], "legacy: 防抖兜底 -> done + 通知")

# ------------------------------------------------------------------ Codex
print("[ChatGPT / Codex]")
cx = P.CodexProvider()
cx.root = os.path.join(FAKE, "codex", "sessions")
roll = os.path.join(cx.root, "2026", "12", "16", "rollout-2026-12-16T10-00-00-abc.jsonl")
proc_cx = {"chatgpt": {"pids": [2], "cpu": 0.0}}
iso = lambda t: time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + ".000Z"
jl(roll, [{"timestamp": iso(t0), "type": "event_msg", "payload": {"type": "task_started", "turn_id": "t1"}}])
touch_time(roll, t0)
st, ev = cx.poll(t0 + 1, proc_cx)
check(st["state"] == "working" and not ev, "task_started -> working")
with open(roll, "a", encoding="utf-8") as f:
    f.write(json.dumps({"timestamp": iso(t0 + 60), "type": "event_msg",
                        "payload": {"type": "task_complete", "turn_id": "t1",
                                    "last_agent_message": "已经把 4 个文件改好了。"}}) + "\n")
touch_time(roll, t0 + 60)
st, ev = cx.poll(t1 := t0 + 61, proc_cx)
check(st["state"] == "done" and len(ev) == 1 and "4 个文件" in ev[0]["summary"], "task_complete -> done + 通知")
check(ev and 59 < ev[0]["duration"] < 62, "耗时从 task_started 计算: %s" % (ev[0]["duration"] if ev else None))

# ------------------------------------------------------------------ Codex 多会话 / guardian_review 子会话
print("[ChatGPT / Codex 多会话与 guardian_review]")
cx4 = P.CodexProvider()
cx4.root = os.path.join(FAKE, "codex_multi", "sessions")
cx4.log_base = os.path.join(FAKE, "no_logs")
cx4.catalog_path = os.path.join(FAKE, "no_cat.db")
m0 = t0 + 2
day = os.path.join(cx4.root, "2026", "12", "22")
main_roll = os.path.join(day, "rollout-2026-12-22T17-42-40-aaa-main.jsonl")
guard_roll = os.path.join(day, "rollout-2026-12-22T15-41-33-bbb-guard.jsonl")
jl(guard_roll, [
    {"timestamp": iso(m0 - 3600), "type": "session_meta",
     "payload": {"id": "guard-1", "parent_thread_id": "main-1", "source": {"subagent": {"other": "guardian"}},
                 "cwd": "C:\\Users\\x\\AppData\\ChatGPT"}},
    {"timestamp": iso(m0 - 3590), "type": "event_msg",
     "payload": {"type": "task_started", "turn_id": "g1",
                 "turn_attribution": {"turn_trigger": "guardian_review"}}},
    {"timestamp": iso(m0 - 3580), "type": "event_msg",
     "payload": {"type": "task_complete", "turn_id": "g1", "last_agent_message": "自动审批通过"}},
])
jl(main_roll, [
    {"timestamp": iso(m0), "type": "session_meta",
     "payload": {"id": "main-1", "source": "vscode", "originator": "Codex Desktop", "cwd": "D:\\LLM-Wiki"}},
    {"timestamp": iso(m0), "type": "event_msg", "payload": {"type": "user_message", "message": "研究一下 AB 测试"}},
    {"timestamp": iso(m0), "type": "event_msg",
     "payload": {"type": "task_started", "turn_id": "mt1",
                 "turn_attribution": {"turn_trigger": "composer"}}},
])
# guardian 子会话的 mtime 比主会话更新：旧版按「最新 mtime 选单个 rollout」会被它抢走
touch_time(guard_roll, m0 + 5)
touch_time(main_roll, m0 + 1)
st, ev = cx4.poll(m0 + 2, proc_cx)
check(st["state"] == "working" and not ev and st["note"] == "处理中",
      "guardian_review 子会话 mtime 更新也不抢主会话：仍 working")
check(st["since"] is not None and abs(st["since"] - m0) <= 1.0, "since 取主会话 task_started 时间")
check((not cx4._is_subagent(main_roll)) and cx4._is_subagent(guard_roll),
      "session_meta(parent_thread_id/source=subagent) 识别为子会话")

# 主会话持续写工具事件、增长超过尾部窗口，但 mtime 冻结在开始时刻（Windows 大文件写缓冲滞后）
t_tool = m0 + 10
for i in range(260):
    jl(main_roll, [{"timestamp": iso(t_tool + i * 0.2), "type": "response_item",
                    "payload": {"type": "custom_tool_call", "name": "shell",
                                "input": "x" * 600, "call_id": "c%d" % i}}], "a")
touch_time(main_roll, m0 + 1)
st, ev = cx4.poll(m0 + 70, proc_cx)
check(st["state"] == "working" and not ev,
      "文件增长而 mtime 冻结：按新写入事件时间判活，仍 working")

# 主会话真正完成：摘要来自主会话，guardian 不会另发通知
t_done = m0 + 80
jl(main_roll, [{"timestamp": iso(t_done), "type": "event_msg",
                "payload": {"type": "task_complete", "turn_id": "mt1",
                            "last_agent_message": "AB 测试研究完成，已整理成报告。"}}], "a")
st, ev = cx4.poll(t_done + 1, proc_cx)
check(st["state"] == "done" and len(ev) == 1 and "AB 测试研究完成" in ev[0]["summary"],
      "主会话 task_complete -> done + 通知（子会话完成不抢摘要）")
check(ev and 78 < ev[0]["duration"] < 82, "耗时从主会话 task_started 算到完成: %s" % (ev[0]["duration"] if ev else None))

# 无 session_meta 的子会话（仅 turn_attribution 标记）也不触发完成
cx5 = P.CodexProvider()
cx5.root = os.path.join(FAKE, "codex_multi2", "sessions")
cx5.log_base = os.path.join(FAKE, "no_logs")
cx5.catalog_path = os.path.join(FAKE, "no_cat.db")
day5 = os.path.join(cx5.root, "2026", "12", "22")
sub_roll = os.path.join(day5, "rollout-2026-12-22T18-00-00-ccc-sub.jsonl")
jl(sub_roll, [
    {"timestamp": iso(m0 + 100), "type": "event_msg",
     "payload": {"type": "task_started", "turn_id": "s1",
                 "turn_attribution": {"turn_trigger": "guardian_review"}}},
    {"timestamp": iso(m0 + 101), "type": "event_msg",
     "payload": {"type": "task_complete", "turn_id": "s1", "last_agent_message": "审批"}},
])
touch_time(sub_roll, m0 + 102)
st, ev = cx5.poll(m0 + 103, proc_cx)
check(st["state"] == "idle" and not ev, "仅 guardian_review 标记的子会话不误报完成")

# ------------------------------------------------------------------ ChatGPT 桌面端（云端会话）
print("[ChatGPT 桌面端：会话目录 + 桌面日志]")
cat_path = os.path.join(FAKE, ".codex", "sqlite", "codex.db")
os.makedirs(os.path.dirname(cat_path), exist_ok=True)
cat = sqlite3.connect(cat_path)
cat.execute("create table local_thread_catalog (thread_id text, display_title text, "
            "source_updated_at real, source_kind text)")
cat.execute("insert into local_thread_catalog values (?,?,?,?)", ("t-old", "旧对话标题", t0 - 3600, "chatgpt"))
cat.commit()


def set_cat(tid, title, upd):
    cat.execute("delete from local_thread_catalog where thread_id=?", (tid,))
    cat.execute("insert into local_thread_catalog values (?,?,?,?)", (tid, title, upd, "chatgpt"))
    cat.commit()


def log_path_for(ts):
    lt = time.localtime(ts)
    d = os.path.join(FAKE, "AppData", "Local", "Codex", "Logs", "%04d" % lt.tm_year,
                     "%02d" % lt.tm_mon, "%02d" % lt.tm_mday)
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "codex-desktop-test-1234-t0-i1-000000-0.log")


def append_log(path, lines, ts):
    with open(path, "a", encoding="utf-8") as f:
        for ln in lines:
            f.write(ln + "\n")
    touch_time(path, ts)


def route_line(ts, action, rid, kind="route"):
    return "%s info [browser-session-registry] IAB_LIFECYCLE %s conversationId=local-chatgpt:%s" % (iso(ts), action, rid)


tc = t0 + 200
logp = log_path_for(tc)
w(logp, "%s info [other] unrelated startup line\n" % iso(tc))
touch_time(logp, tc)
cx1 = P.CodexProvider()
st, ev = cx1.poll(tc + 1, proc_cx)
check(st["state"] == "idle" and not ev, "云端基线：idle 且不通知")
check("旧对话标题" in st["summary"], "云端基线：展示最近会话标题 %r" % st["summary"])

# 第 1 轮：路由创建 -> 执行中；目录先刷新、路由后取消 -> 完成后通知
ta = tc + 5
append_log(logp, [route_line(ta, "captured session route", "aaaa0001-0000-0000-0000-000000000001"),
                  route_line(ta, "prepared local Work session route", "aaaa0001-0000-0000-0000-000000000001")], ta)
st, ev = cx1.poll(ta + 0.5, proc_cx)
check(st["state"] == "working" and not ev and st["note"] == "处理中", "本地 Work 会话路由创建 -> working / 处理中")
check(st["since"] is not None and abs(st["since"] - ta) <= 1.0, "执行中计时从路由创建时间起算")

st, ev = cx1.poll(ta + 6, proc_cx)
check(st["state"] == "working" and not ev, "执行期间持续 working")

tb = ta + 12
set_cat("t-new", "## 优化界面方法", tb - 0.6)
st, ev = cx1.poll(tb - 3, proc_cx)
check(st["state"] == "working" and not ev and st["note"] == "收尾中",
      "目录已刷新但路由未结束 -> 仍 working / 收尾中，不抢跑通知")

append_log(logp, [route_line(tb, "canceled local Work session route", "aaaa0001-0000-0000-0000-000000000001")], tb)
st, ev = cx1.poll(tb + 0.3, proc_cx)
check(st["state"] == "done" and len(ev) == 1 and "优化界面方法" in ev[0]["summary"],
      "路由取消 -> done + 通知（标题已清洗 Markdown）: %r" % (ev[0]["summary"] if ev else None))
check(ev and 11 < ev[0]["duration"] < 14, "耗时从路由创建算到结束: %s" % (ev[0]["duration"] if ev else None))
st, ev = cx1.poll(tb + 1.0, proc_cx)
check(st["state"] == "done" and not ev, "同一完成事件不重复通知")
st, ev = cx1.poll(tb + 25, proc_cx)
check(st["state"] == "idle" and not ev, "完成后展示 20s 再回落 idle")

# 第 2 轮：只 captured（切换会话的绑定）不算执行中；prepared 才开始；取消后走宽限期兜底
tb2 = tb + 40
append_log(logp, [route_line(tb2, "captured session route", "bbbb0002-0000-0000-0000-000000000002")], tb2)
st, ev = cx1.poll(tb2 + 0.3, proc_cx)
check(st["state"] == "idle" and not ev, "仅 captured 路由绑定不算执行中")
append_log(logp, [route_line(tb2 + 0.5, "prepared local Work session route", "bbbb0002-0000-0000-0000-000000000002")], tb2 + 0.5)
st, ev = cx1.poll(tb2 + 0.8, proc_cx)
check(st["state"] == "working" and not ev, "prepared local Work 路由 -> working")
tc2 = tb2 + 5
append_log(logp, [route_line(tc2, "canceled local Work session route", "bbbb0002-0000-0000-0000-000000000002")], tc2)
st, ev = cx1.poll(tc2 + 0.3, proc_cx)
check(st["state"] == "working" and st["note"] == "收尾中" and not ev,
      "路由取消但目录未同步 -> working / 收尾中")
st, ev = cx1.poll(tc2 + cx1.CANCEL_GRACE + 0.5, proc_cx)
check(st["state"] == "done" and len(ev) == 1 and "优化界面方法" in ev[0]["summary"],
      "超过宽限期 -> 兜底 done + 最近会话标题")

# 第 3 轮：日历刷新（statusAfter=active-tpp-turn）也能驱动进行中；取消后交给目录更新
tb3 = tc2 + 30
append_log(logp, [
    "%s info [electron-message-handler] chatgpt_conversation_refetch_completed asyncStatus=3 conversationId=6b225d76-8098-83ee-b65d-bcbc0a745b9f reason=image_generation_poll statusAfter=active-tpp-turn statusBefore=active-tpp-turn" % iso(tb3),
], tb3)
st, ev = cx1.poll(tb3 + 0.3, proc_cx)
check(st["state"] == "working" and not ev, "日志 statusAfter=active-tpp-turn -> working")
set_cat("t-new", "优化界面方法 v2", tb3 + 4)
append_log(logp, [
    route_line(tb3 + 5, "canceled local Work session route", "bbbb0002-0000-0000-0000-000000000002"),
    "%s info [electron-message-handler] chatgpt_conversation_refetch_completed asyncStatus=null conversationId=6b225d76-8098-83ee-b65d-bcbc0a745b9f reason=image_generation_poll statusAfter=idle statusBefore=idle" % iso(tb3 + 5),
], tb3 + 5)
st, ev = cx1.poll(tb3 + 5.3, proc_cx)
check(st["state"] == "done" and len(ev) == 1 and "优化界面方法 v2" in ev[0]["summary"],
      "tpp 状态 + 目录刷新 -> done + 新标题: %r" % (ev[0]["summary"] if ev else None))

# 启动时正在执行：从日志尾部重建进行中的会话
cx2 = P.CodexProvider()
tb4 = tb3 + 40
append_log(logp, [route_line(tb4, "prepared local Work session route", "cccc0003-0000-0000-0000-000000000003")], tb4)
st, ev = cx2.poll(tb4 + 2, proc_cx)
check(st["state"] == "working" and not ev, "启动时正在执行 -> 回读日志尾部识别为 working")
check(st["since"] is not None and abs(st["since"] - tb4) <= 1.0, "进行中计时沿用路由创建时间")
set_cat("t-new", "启动时正在跑的任务", tb4 + 8)
append_log(logp, [route_line(tb4 + 9, "canceled local Work session route", "cccc0003-0000-0000-0000-000000000003")], tb4 + 9)
st, ev = cx2.poll(tb4 + 9.3, proc_cx)
check(st["state"] == "done" and len(ev) == 1 and "启动时正在跑的任务" in ev[0]["summary"],
      "启动后完成的这一轮 -> done + 通知")

st, ev = cx2.poll(tb4 + 20, {})
check(st["state"] == "off", "ChatGPT 进程退出 -> off")

# 第 4 轮：新版桌面端日志 —— conversationId 不再带 local-chatgpt: 前缀
print("[ChatGPT 桌面端：新版路由 ID 格式]")
cx3 = P.CodexProvider()
tn = tb4 + 60
logp3 = log_path_for(tn)
w(logp3, "%s info [other] unrelated startup line\n" % iso(tn))
touch_time(logp3, tn)
st, ev = cx3.poll(tn + 1, proc_cx)
check(st["state"] == "idle" and not ev, "新版日志基线：idle 且不通知")


def raw_route(ts, action, cid):
    return ("%s info [browser-session-registry] IAB_LIFECYCLE %s conversationId=%s "
            "ownerWebContentsId=1 windowId=1" % (iso(ts), action, cid))


TUID = "6b225d76-8098-83ee-b65d-bcbc0a745b9f"
t1n = tn + 5
append_log(logp3, [raw_route(t1n, "captured session route", TUID),
                   raw_route(t1n, "prepared local Work session route", TUID)], t1n)
st, ev = cx3.poll(t1n + 0.5, proc_cx)
check(st["state"] == "working" and st["note"] == "处理中", "裸 UUID 路由（新版日志）prepared -> working")
st, ev = cx3.poll(t1n + 4, proc_cx)
check(st["state"] == "working" and not ev, "裸 UUID 执行期间持续 working")
t2n = t1n + 8
set_cat("t-new", "优化界面方法", t2n)
append_log(logp3, [raw_route(t2n, "canceled local Work session route", TUID)], t2n)
st, ev = cx3.poll(t2n + 0.3, proc_cx)
check(st["state"] == "done" and len(ev) == 1 and "优化界面方法" in ev[0]["summary"],
      "裸 UUID 路由 canceled -> done + 通知")
st, ev = cx3.poll(t2n + 25, proc_cx)
check(st["state"] == "idle" and not ev, "新版日志完成后回落 idle")

# 新建会话的临时 ID：client-new-thread:<uuid>
t3n = t2n + 40
NEWID = "client-new-thread:409a37ec-80f1-49af-ab62-274727605d8c"
append_log(logp3, [raw_route(t3n, "captured session route", NEWID)], t3n)
st, ev = cx3.poll(t3n + 0.4, proc_cx)
check(st["state"] == "idle" and not ev, "client-new-thread 仅 captured 不算执行中")
t3b = t3n + 2
append_log(logp3, [raw_route(t3b, "prepared local Work session route", NEWID)], t3b)
st, ev = cx3.poll(t3b + 0.4, proc_cx)
check(st["state"] == "working" and not ev, "client-new-thread prepared -> working")
t4n = t3b + 6
set_cat("t-new", "新建会话里的任务", t4n)
append_log(logp3, [raw_route(t4n, "canceled local Work session route", NEWID)], t4n)
st, ev = cx3.poll(t4n + 0.3, proc_cx)
check(st["state"] == "done" and len(ev) == 1 and "新建会话里的任务" in ev[0]["summary"],
      "client-new-thread canceled -> done + 通知")

# ------------------------------------------------------------------ Grok
print("[Grok Bot]")
gk = P.GrokProvider()
gk.dir = os.path.join(FAKE, "grok")
blob = os.path.join(gk.dir, "chat.blob")
proc_gk = {"grok bot": {"pids": [3], "cpu": 0.0}}

def write_blob(entries, t):
    o = {"schemaVersion": 1, "value": {"entries": entries, "epochHint": 1, "acceptedSequenceHint": len(entries), "persistedAt": int(t * 1000)}}
    w(blob, json.dumps(o, ensure_ascii=False))
    touch_time(blob, t)

ents = [{"kind": "message", "id": "m1", "role": "user", "content": "查一下今天的热点", "isStreaming": False, "timestampMs": int(t0 * 1000)}]
write_blob(ents, t0)
st, ev = gk.poll(t0 + 0.5, proc_gk)
check(st["state"] == "working" and not ev, "用户消息 -> working")
# 助手持续输出
for dt in (3, 6, 9):
    ents = ents + [{"kind": "send-message", "id": "s%d" % dt, "message": {"type": "text", "content": "部分输出..."}, "timestampMs": int((t0 + dt) * 1000)}]
    write_blob(ents, t0 + dt)
    st, ev = gk.poll(t0 + dt + 0.3, proc_gk)
    check(st["state"] == "working" and not ev, "输出中 t+%ds 仍 working" % dt)
# 最终输出后静默
final_ts = t0 + 10
ents = ents + [{"kind": "send-message", "id": "sfinal", "message": {"type": "text", "content": "今天的热点有 **三条**：..."}, "timestampMs": int(final_ts * 1000)}]
write_blob(ents, final_ts)
st, ev = gk.poll(final_ts + 1, proc_gk)
check(st["state"] == "working" and not ev, "最终输出刚出现 -> 仍 working（静默窗口）")
st, ev = gk.poll(final_ts + 5, proc_gk)
check(st["state"] == "working" and not ev, "静默 5s < QUIET_DONE -> 仍 working")
st, ev = gk.poll(final_ts + gk.QUIET_DONE + 1, proc_gk)
check(st["state"] == "done" and len(ev) == 1 and "三条" in ev[0]["summary"], "静默 + CPU 低 -> done + 通知")
# 等待用户输入表单
ents = ents + [{"kind": "send-message", "id": "form1", "message": {"type": "user-form", "formRequest": {}}, "timestampMs": int((final_ts + 30) * 1000)}]
write_blob(ents, final_ts + 30)
st, ev = gk.poll(final_ts + 31, proc_gk)
check(st["state"] == "idle" and st["note"] == "等待你输入" and not ev, "user-form -> idle/等待你输入，不误报完成")

# ------------------------------------------------------------------ Grok stale / selection
print("[Grok Bot stale]")
gk2 = P.GrokProvider()
gk2.dir = os.path.join(FAKE, "grok_stale")
os.makedirs(gk2.dir, exist_ok=True)
blob2 = os.path.join(gk2.dir, "old.blob")
old_ts = t0 - 50 * 3600


def write_blob_at(path, entries, persisted, mtime):
    w(path, json.dumps({"schemaVersion": 1, "value": {"entries": entries, "persistedAt": int(persisted * 1000)}}))
    touch_time(path, mtime)


ents_old = [
    {"kind": "send-message", "id": "o1", "message": {"type": "text", "content": "很久以前完成的任务"},
     "timestampMs": int((old_ts - 20) * 1000)},
    {"kind": "send-message", "id": "o2", "message": {"type": "text", "content": "很久以前完成的最终回答。"},
     "timestampMs": int(old_ts * 1000)},
]
write_blob_at(blob2, ents_old, t0, t0)      # 条目是 50 小时前的，但文件 mtime 是现在
st, ev = gk2.poll(t0 + 1, proc_gk)
check(st["state"] == "idle" and not ev, "旧会话被桌面端刷新 mtime -> idle，不显示执行中、不通知")
check("很久以前" in st["summary"], "旧会话仍展示历史摘要")

touch_time(blob2, t0 + 31)                   # 再次同步碰 mtime
st, ev = gk2.poll(t0 + 32, proc_gk)
check(st["state"] == "idle" and not ev, "再次刷新 mtime 也不翻成执行中")

# 新会话：文件 mtime 不是最新（马上会被旧 blob 的同步盖过），但条目时间最新 -> 仍应选中
blob3 = os.path.join(gk2.dir, "live.blob")
write_blob_at(blob3, [{"kind": "message", "id": "m9", "role": "user", "content": "新任务",
                       "isStreaming": False, "timestampMs": int((t0 + 40) * 1000)}], t0 + 40, t0 + 40)
touch_time(blob2, t0 + 45)                   # 旧 blob mtime 更新
st, ev = gk2.poll(t0 + 40.5, proc_gk)
check(st["state"] == "working" and not ev, "按条目时间选出真正活跃的会话（忽略 mtime 干扰）")
check(st["since"] is not None and abs(st["since"] - (t0 + 40)) < 0.5, "执行中计时从该会话的事件时间起算")

# ------------------------------------------------------------------ Grok 1.15 kblob / delegation
print("[Grok Bot kblob / delegation]")
gk3 = P.GrokProvider()
gk3.dir = os.path.join(FAKE, "grok_kblob")
kblob = os.path.join(gk3.dir, "chat.kblob")
meta_kblob = os.path.join(gk3.dir, "meta.kblob")
GROK_KEY = '"sand.client.slice.account.auth0%7Cuser_test.transcript.replicas.main-conversation"'


def write_kblob_at(path, key, entries, persisted, mtime):
    body = json.dumps({"schemaVersion": 1, "value": {"entries": entries, "persistedAt": int(persisted * 1000)}},
                      ensure_ascii=False)
    w(path, json.dumps(key) + "\n" + body)
    touch_time(path, mtime)


def write_kblob(entries, t):
    write_kblob_at(kblob, GROK_KEY, entries, t, t)


kb0 = t0 + 60
ents_k = [{"kind": "message", "id": "ku1", "role": "user", "content": "清理并验证",
           "isStreaming": False, "timestampMs": int(kb0 * 1000)}]
write_kblob(ents_k, kb0)
# 非会话 kblob 的 mtime 更新，也不能参与活跃会话选择。
write_kblob_at(meta_kblob, "sand.client.slice.account.auth0%7Cuser_test.roster.last-roster", [], kb0 + 4, kb0 + 4)
st, ev = gk3.poll(kb0 + 0.5, proc_gk)
check(st["state"] == "working" and not ev, "新版 kblob（首行存储 key + 第二行 JSON）可读，用户消息 -> working")
check(gk3._parse_file(meta_kblob) is None, "roster / selection / usage 等非 transcript kblob 被忽略")

ents_k += [
    {"kind": "send-message", "id": "kt1", "message": {"type": "text", "content": "好，我马上通知 @飞牛管家"},
     "timestampMs": int((kb0 + 1) * 1000)},
    {"kind": "message", "id": "agent-outbound-test1", "role": "assistant", "content": "请清理并验证，完成后回报",
     "isStreaming": False, "toAgent": {"id": "sub-1", "name": "飞牛管家", "kind": "agent"},
     "timestampMs": int((kb0 + 2) * 1000)},
    {"kind": "send-message", "id": "kt2", "message": {"type": "text", "content": "已同步给 @飞牛管家，等它回报"},
     "timestampMs": int((kb0 + 3) * 1000)},
]
write_kblob(ents_k, kb0 + 3)
st, ev = gk3.poll(kb0 + 3.5, proc_gk)
check(st["state"] == "working" and "等待 @飞牛管家 回报" in st["note"] and not ev,
      "委派后的‘已同步’中间说明不抢当最终回复，保持等待子智能体")
st, ev = gk3.poll(kb0 + 14, proc_gk)
check(st["state"] == "working" and not ev, "委派期间中间文本静默超过 QUIET_DONE 仍不误报完成")
st, ev = gk3.poll(kb0 + 303, proc_gk)
check(st["state"] == "working" and not ev, "子智能体长任务超过普通 300 秒超时仍保持执行中")

ents_k.append({"kind": "message", "id": "kr1", "role": "user", "content": "已清理并验证完成",
               "fromAgent": {"id": "sub-1", "name": "飞牛管家"}, "isStreaming": False,
               "timestampMs": int((kb0 + 304) * 1000)})
write_kblob(ents_k, kb0 + 304)
st, ev = gk3.poll(kb0 + 306, proc_gk)
check(st["state"] == "working" and "子智能体已回报" in st["note"] and not ev,
      "fromAgent 回报 -> 主智能体整理结果中，而非新用户任务")
ents_k.append({"kind": "send-message", "id": "kfinal", "message": {"type": "text", "content": "清理和验证均已完成"},
               "timestampMs": int((kb0 + 307) * 1000)})
write_kblob(ents_k, kb0 + 307)
st, ev = gk3.poll(kb0 + 308.6, proc_gk)
check(st["state"] == "working" and not ev, "委派回报后的最终回复仍走正常静默窗口")
st, ev = gk3.poll(kb0 + 318, proc_gk)
check(st["state"] == "done" and len(ev) == 1 and "清理和验证" in ev[0]["summary"]
      and ev[0]["duration"] >= 300, "最终回复 -> done + 摘要，耗时保留从本轮用户消息起算")
st, ev = gk3.poll(kb0 + 319, proc_gk)
check(not ev, "委派任务完成事件不重复通知")
ents_k.append({"kind": "send-message", "id": "kwidget", "message": {"type": "widget", "widget": {
    "prompt": "接下来选哪项？", "options": [{"label": "继续", "value": "继续"}]}},
    "timestampMs": int((kb0 + 322) * 1000)})
write_kblob(ents_k, kb0 + 322)
st, ev = gk3.poll(kb0 + 323, proc_gk)
check(st["state"] == "idle" and st["note"] == "等待你输入" and not ev,
      "widget 选择卡片 -> idle/等待你输入")

# 自动监督回报虽然也是 agent-outbound + toAgent，但不是待执行委派。
gk4 = P.GrokProvider()
gk4.dir = os.path.join(FAKE, "grok_supervisor")
sup = os.path.join(gk4.dir, "sup.kblob")
sup0 = kb0 + 330
ents_sup = [
    {"kind": "send-message", "id": "sup-final", "message": {"type": "text", "content": "每日资讯已投递"},
     "timestampMs": int(sup0 * 1000)},
    {"kind": "message", "id": "agent-outbound-supervisor", "role": "assistant",
     "content": "监督回报：任务名「每日 AI 资讯」。结果：成功。", "isStreaming": False,
     "toAgent": {"id": "main", "name": "Grok Bot", "kind": "agent"},
     "timestampMs": int((sup0 + 1) * 1000)},
]
write_kblob_at(sup, GROK_KEY, ents_sup, sup0 + 1, sup0 + 1)
parsed_sup = gk4._parse_file(sup)
check(parsed_sup and parsed_sup[1][0] == "assistant_text", "监督回报型 agent-outbound 不误判为等待子智能体")
st, ev = gk4.poll(sup0 + 12, proc_gk)
check(st["state"] == "idle" and "每日资讯" in st["summary"] and not ev,
      "监督回报落在最终回复之后仍按历史完成处理，不通知、不转执行中")

# ------------------------------------------------------------------ Cursor
print("[Cursor]")
cu = P.CursorProvider()
proc_cu = {"cursor": {"pids": [4], "cpu": 0.0}}
st, _ = cu.poll(t0, proc_cu)
check(st["state"] == "idle", "运行且 CPU 0 -> idle")
t = t0
ev_all = []
for i in range(6):
    t += 0.6
    proc_cu["cursor"]["cpu"] = 0.25
    st, ev = cu.poll(t, proc_cu)
    ev_all += ev
check(st["state"] == "working" and not ev_all, "持续高 CPU -> working")
for i in range(18):
    t += 1.0
    proc_cu["cursor"]["cpu"] = 0.0
    st, ev = cu.poll(t, proc_cu)
    ev_all += ev
check(st["state"] == "done" and len(ev_all) == 1, "CPU 回落持续 8s -> done + 1 个通知")
check(ev_all and "可能已完成" in ev_all[0]["summary"], "Cursor 摘要标明是推断结果")

# ------------------------------------------------------------------ Antigravity
print("[Antigravity]")
ag = P.AntigravityProvider()
ag.base = os.path.join(FAKE, "antigravity")
ag.db_path = os.path.join(ag.base, "conversation_summaries.db")
ag.brain_dir = os.path.join(ag.base, "brain")
os.makedirs(ag.base, exist_ok=True)
proc_ag = {"antigravity": {"pids": [5], "cpu": 0.0}}
at0 = t0
con = sqlite3.connect(ag.db_path)
con.execute("create table conversation_summaries (conversation_id text primary key, title text, preview text, "
            "step_count integer, last_modified_time text, status text, not_fully_idle integer, "
            "last_user_input_time text)")
con.commit()


def ag_iso(ts):
    # 保留 ts 的真实小数部分，否则「计时从 last_user_input_time 起算」会随运行时刻的秒内偏移随机失败
    sec = int(ts)
    us = int(round((ts - sec) * 1e6))
    if us >= 1000000:
        sec, us = sec + 1, 0
    return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(sec)) + ".%06d+00:00" % us


def ag_set(cid, title, steps, lmt, status, lui, preview=None, nfi=0):
    con.execute("insert or replace into conversation_summaries values (?,?,?,?,?,?,?,?)",
                (cid, title, preview if preview is not None else title, steps, ag_iso(lmt), status, nfi, ag_iso(lui)))
    con.commit()


def ag_transcript(cid, lines):
    path = os.path.join(ag.brain_dir, cid, ".system_generated", "logs", "transcript.jsonl")
    jl(path, lines)


CID = "11111111-2222-3333-4444-555555555555"
# 历史会话（IDLE）作基线
ag_set(CID, "历史会话标题", 12, at0 - 3600, "CASCADE_RUN_STATUS_IDLE", at0 - 3610)
st, ev = ag.poll(at0, proc_ag)
check(st["state"] == "idle" and not ev and "历史会话标题" in st["summary"], "启动基线：历史会话不通知，展示最近标题")

# 新一轮开始：status 变 RUNNING，last_user_input_time 即轮次起点
ts_in = at0 + 5
ag_set(CID, "历史会话标题", 13, ts_in, "CASCADE_RUN_STATUS_RUNNING", ts_in)
st, ev = ag.poll(at0 + 5.3, proc_ag)
check(st["state"] == "working" and not ev, "status=RUNNING -> 执行中")
check(st["since"] is not None and abs(st["since"] - ts_in) < 0.5, "计时从 last_user_input_time 起算")

# 过程中 step_count 增长、last_modified_time 刷新
ag_set(CID, "历史会话标题", 14, at0 + 11, "CASCADE_RUN_STATUS_RUNNING", ts_in)
st, ev = ag.poll(at0 + 11.2, proc_ag)
check(st["state"] == "working" and not ev and st["note"] == "执行中", "过程中持续执行中、不重复通知")

# 完成：status 回到 IDLE，transcript 末条助手回复作摘要
ts_done = at0 + 20
ag_set(CID, "图片 Token 对比", 15, ts_done, "CASCADE_RUN_STATUS_IDLE", ts_in)
ag_transcript(CID, [
    {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE",
     "created_at": "2026-12-16T10:39:23Z", "content": "<USER_REQUEST>问题</USER_REQUEST>"},
    {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE", "content": "",
     "tool_calls": [{"name": "search_web"}]},
    {"step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
     "content": "## 结论\n图片比文字更费 token"},
])
st, ev = ag.poll(at0 + 20.4, proc_ag)
check(st["state"] == "done" and len(ev) == 1, "status 回到 IDLE -> done + 1 个通知")
check(ev and "图片比文字更费 token" in ev[0]["summary"], "摘要取 brain/transcript 最后一条助手回复（而非自动标题）")
check(ev and ev[0]["duration"] is not None and abs(ev[0]["duration"] - (20.4 - 5)) < 1.0, "耗时从用户输入时刻起算")
st, ev = ag.poll(at0 + 21.0, proc_ag)
check(st["state"] == "done" and not ev, "同一轮不重复通知")
st, ev = ag.poll(at0 + 45.0, proc_ag)
check(st["state"] == "idle" and not ev, "完成态保持 20s 后回落 idle")

# 两次轮询之间就结束的一轮（开始即完成）：轮次签名变化 + 新鲜 + ≥2 步
ts_in2, ts_done2 = at0 + 50, at0 + 58
ag_set(CID, "图片 Token 对比", 17, ts_done2, "CASCADE_RUN_STATUS_IDLE", ts_in2)
st, ev = ag.poll(at0 + 58.5, proc_ag)
check(st["state"] == "done" and len(ev) == 1 and abs(ev[0]["duration"] - 8.5) < 1.0,
      "没看到 RUNNING 的快速完成轮次也能补报")

# 新会话 + 无 transcript -> 用标题兜底
CID2 = "22222222-2222-3333-4444-555555555555"
ag_set(CID2, "新会话标题", 2, at0 + 62, "CASCADE_RUN_STATUS_IDLE", at0 + 60)
st, ev = ag.poll(at0 + 62.5, proc_ag)
check(st["state"] == "done" and len(ev) == 1 and "新会话标题" in ev[0]["summary"],
      "新会话完成没有 transcript 时退回会话标题")

# 陈旧的已完成轮次（超过 30s）只更新状态、不补报
ts_in3, ts_done3 = at0 + 70, at0 + 71
ag_set(CID, "更新标题", 19, ts_done3, "CASCADE_RUN_STATUS_IDLE", ts_in3)
st, ev = ag.poll(at0 + 110, proc_ag)
check(not ev and st["state"] == "idle", "超过新鲜窗口的完成不补弹通知")

# 后台任务 / 子智能体仍在跑：status 回到 IDLE，但 not_fully_idle=1（界面显示 "1 task running"）
print("[Antigravity 后台任务]")
ts_bg_in = at0 + 120
ag_set(CID, "更新标题", 23, ts_bg_in, "CASCADE_RUN_STATUS_RUNNING", ts_bg_in)
st, ev = ag.poll(ts_bg_in + 0.5, proc_ag)
check(st["state"] == "working" and not ev, "后台任务场景：本轮开始执行")
ts_bg_wait = at0 + 128
ag_set(CID, "更新标题", 25, ts_bg_wait, "CASCADE_RUN_STATUS_IDLE", ts_bg_in, nfi=1)
st, ev = ag.poll(ts_bg_wait + 0.5, proc_ag)
check(st["state"] == "working" and not ev and st["note"] == "执行中",
      "status=IDLE 但 not_fully_idle=1 -> 仍执行中（不误报完成）")
check(st["since"] is not None and abs(st["since"] - ts_bg_in) < 0.5, "后台任务等待期间计时不重置")
st, ev = ag.poll(ts_bg_wait + 12, proc_ag)
check(st["state"] == "working" and not ev, "后台任务等待期间 lmt 不更新也不误判完成")
ag_transcript(CID, [
    {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE",
     "created_at": "2026-12-23T07:17:16Z", "content": "<USER_REQUEST>排查 404</USER_REQUEST>"},
    {"step_index": 1, "source": "MODEL", "type": "GENERIC", "status": "RUNNING",
     "created_at": "2026-12-23T07:19:20Z", "content": "Tool is running"},
    {"step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
     "content": "正在排查，马上给出根因"},
])
st, ev = ag.poll(ts_bg_wait + 13, proc_ag)
check(st["state"] == "working" and not ev, "模型已输出中间说明但后台工具仍 RUNNING -> 不当作最终回复")
ts_bg_done = at0 + 152
ag_transcript(CID, [
    {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE",
     "created_at": "2026-12-23T07:17:16Z", "content": "<USER_REQUEST>排查 404</USER_REQUEST>"},
    {"step_index": 1, "source": "MODEL", "type": "GENERIC", "status": "DONE",
     "created_at": "2026-12-23T07:19:20Z", "content": "Tool done"},
    {"step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
     "content": "## 根因与永久修复\n已修复子目录 404"},
])
ag_set(CID, "更新标题", 27, ts_bg_done, "CASCADE_RUN_STATUS_IDLE", ts_bg_in, nfi=0)
st, ev = ag.poll(ts_bg_done + 0.5, proc_ag)
check(st["state"] == "done" and len(ev) == 1, "后台任务结束（not_fully_idle=0）-> done + 通知")
check(ev and "根因与永久修复" in ev[0]["summary"], "完成后摘要取最终回复（不是中间说明）")
check(ev and ev[0]["duration"] is not None and abs(ev[0]["duration"] - (ts_bg_done + 0.5 - ts_bg_in)) < 1.0,
      "耗时从本轮 last_user_input_time 起算")
st, ev = ag.poll(ts_bg_done + 30, proc_ag)
check(st["state"] == "idle" and not ev, "后台任务完成后回落 idle")

# 启动时 status=IDLE 但 not_fully_idle=1 -> 直接显示执行中（不通知），等它归零再报完成
ag_bg = P.AntigravityProvider()
ag_bg.base, ag_bg.db_path, ag_bg.brain_dir = ag.base, ag.db_path, ag.brain_dir
CID3 = "33333333-2222-3333-4444-555555555555"
ts_bg3 = at0 + 160
ag_set(CID3, "后台任务会话", 6, ts_bg3, "CASCADE_RUN_STATUS_IDLE", ts_bg3, nfi=1)
st, ev = ag_bg.poll(ts_bg3 + 5, proc_ag)
check(st["state"] == "working" and not ev and abs(st["since"] - ts_bg3) < 0.5,
      "启动时 not_fully_idle=1 -> 直接执行中且不通知")
ag_set(CID3, "后台任务会话", 7, ts_bg3 + 9, "CASCADE_RUN_STATUS_IDLE", ts_bg3, nfi=0)
st, ev = ag_bg.poll(ts_bg3 + 9.5, proc_ag)
check(st["state"] == "done" and len(ev) == 1 and "后台任务会话" in ev[0]["summary"],
      "启动时正在等后台任务的会话结束后正常通知")

# 启动时正在执行 -> 直接 working；完成后照常通知
ag2 = P.AntigravityProvider()
ag2.base, ag2.db_path, ag2.brain_dir = ag.base, ag.db_path, ag.brain_dir
t_start = at0 + 200
ag_set(CID, "更新标题", 21, t_start, "CASCADE_RUN_STATUS_RUNNING", t_start)
st, ev = ag2.poll(t_start + 0.5, proc_ag)
check(st["state"] == "working" and not ev, "启动时已在执行中 -> 直接显示执行中、不通知")
ag_set(CID, "更新标题", 22, t_start + 6, "CASCADE_RUN_STATUS_IDLE", t_start)
st, ev = ag2.poll(t_start + 6.5, proc_ag)
check(st["state"] == "done" and len(ev) == 1, "启动时进行中的会话完成后正常通知")
st, ev = ag2.poll(t_start + 7.0, {})
check(st["state"] == "off" and not ev, "进程退出 -> 未运行")

con.close()

# ------------------------------------------------------------------ Gemini
print("[Gemini]")
gm = P.GeminiProvider()
gm.log_path = os.path.join(FAKE, "gemini", "logs", "gemini.log")
proc_gm = {"gemini": {"pids": [6, 7, 8], "cpu": 0.0}}


def gm_iso(ts):
    sec = int(ts)
    ms = int(round((ts - sec) * 1000))
    if ms >= 1000:
        sec, ms = sec + 1, 0
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(sec)) + ".%03dZ" % ms


def gm_line(ts, phase, tools="false"):
    return ("[%s] [INFO] [turn_lifecycle] Received a web turn-lifecycle emit; "
            "phase and clientTools: %s %s\n" % (gm_iso(ts), phase, tools))


gt0 = t0 + 300
# 历史一轮（已结束）作基线，混入无关日志行
w(gm.log_path, "[%s] [INFO] [helper_ipc] Sending command to helper: SET_CRASH_ANNOTATION\n" % gm_iso(gt0 - 120))
w(gm.log_path, gm_line(gt0 - 100, "start") + gm_line(gt0 - 92, "complete"), "a")
st, ev = gm.poll(gt0 - 90, proc_gm)
check(st["state"] == "idle" and not ev, "启动基线：历史 turn_lifecycle 不通知 -> idle")

# 新的一轮开始
gs1 = gt0 + 1
w(gm.log_path, gm_line(gs1, "start"), "a")
st, ev = gm.poll(gt0 + 1.5, proc_gm)
check(st["state"] == "working" and not ev and st["note"] == "处理中", "turn start -> 执行中")
check(st["since"] is not None and abs(st["since"] - gs1) < 0.01, "计时从 turn start 的时间戳起算")
st, ev = gm.poll(gt0 + 3.0, proc_gm)
check(st["state"] == "working" and not ev, "执行中不重复通知")

# 完成
gd1 = gt0 + 10
w(gm.log_path, gm_line(gd1, "complete"), "a")
st, ev = gm.poll(gt0 + 10.5, proc_gm)
check(st["state"] == "done" and len(ev) == 1, "turn complete -> done + 1 个通知")
check(ev and ev[0]["app"] == "Gemini" and ev[0]["summary"] == "本轮回复已完成", "摘要为固定文案")
check(ev and ev[0]["duration"] is not None and abs(ev[0]["duration"] - 9.5) < 1.0,
      "耗时从 turn start 起算: %.2f" % (ev[0]["duration"] if ev else -1))
st, ev = gm.poll(gt0 + 11.0, proc_gm)
check(st["state"] == "done" and not ev, "同一轮不重复通知")
st, ev = gm.poll(gt0 + 35.0, proc_gm)
check(st["state"] == "idle" and not ev, "完成态保持 20s 后回落 idle")

# 两次轮询之间就结束的一轮（start 和 complete 一次读到）
gs2, gd2 = gt0 + 40, gt0 + 44
w(gm.log_path, gm_line(gs2, "start") + gm_line(gd2, "complete"), "a")
st, ev = gm.poll(gt0 + 45.0, proc_gm)
check(st["state"] == "done" and len(ev) == 1 and abs(ev[0]["duration"] - 5.0) < 1.0,
      "没看到 start 的快速完成轮次也能补报")

# 被切成两半的行（写到一半）：没换行前不算，补齐后才生效
gs3, gd3 = gt0 + 50, gt0 + 55
line = gm_line(gs3, "start")
w(gm.log_path, line[:40], "a")
st, ev = gm.poll(gt0 + 50.2, proc_gm)
check(st["state"] != "working" and not ev, "半行日志不误判")
w(gm.log_path, line[40:], "a")
st, ev = gm.poll(gt0 + 50.5, proc_gm)
check(st["state"] == "working" and not ev, "补齐换行后才进入执行中")
w(gm.log_path, gm_line(gd3, "complete"), "a")
st, ev = gm.poll(gt0 + 55.5, proc_gm)
check(st["state"] == "done" and len(ev) == 1, "补齐后的轮次正常完成")

# 日志里只有 complete 没有 start（起点在基线之前）：不误报
w(gm.log_path, gm_line(gt0 + 60, "complete"), "a")
st, ev = gm.poll(gt0 + 60.5, proc_gm)
check(st["state"] != "working" and not ev, "孤立的 complete 不误报完成")

# 启动时正在执行 -> 直接执行中；之后补上 complete 正常通知
gm2 = P.GeminiProvider()
gm2.log_path = os.path.join(FAKE, "gemini2", "gemini.log")
t_start = gt0 + 100
w(gm2.log_path, gm_line(t_start - 30, "start") + gm_line(t_start - 20, "complete")
  + gm_line(t_start, "start"))
st, ev = gm2.poll(t_start + 0.5, proc_gm)
check(st["state"] == "working" and not ev and abs(st["since"] - t_start) < 0.01,
      "启动时已在执行中 -> 直接显示执行中、不通知")
w(gm2.log_path, gm_line(t_start + 8, "complete"), "a")
st, ev = gm2.poll(t_start + 8.5, proc_gm)
check(st["state"] == "done" and len(ev) == 1 and abs(ev[0]["duration"] - 8.0) < 1.0,
      "启动时进行中的轮次完成后正常通知")
st, ev = gm2.poll(t_start + 9.0, {})
check(st["state"] == "off" and not ev, "Gemini 进程退出 -> 未运行")

# 桌面端重启导致日志轮转（文件被截断重写）：执行中被中断 -> 收尾为完成
gm3 = P.GeminiProvider()
gm3.log_path = os.path.join(FAKE, "gemini3", "gemini.log")
w(gm3.log_path, gm_line(t_start - 10, "start"))
st, ev = gm3.poll(t_start + 1, proc_gm)
check(st["state"] == "working", "轮转前处于执行中")
w(gm3.log_path, "[%s] [INFO] [window_manager] WebContents did-finish-load: https://gemini.google.com/app\n"
  % gm_iso(t_start + 5), "w")       # 新文件变小，且没有新的 turn
st, ev = gm3.poll(t_start + 6, proc_gm)
check(st["state"] == "done" and len(ev) == 1, "执行中遇到日志轮转（应用重启）-> 收尾为完成")

# 一直等不到 complete 的轮次过期回落
gm3_stale = P.GeminiProvider()
gm3_stale.log_path = os.path.join(FAKE, "gemini4", "gemini.log")
w(gm3_stale.log_path, gm_line(t_start, "start"))
st, ev = gm3_stale.poll(t_start + 1, proc_gm)
check(st["state"] == "working", "新实例读到 start -> 执行中")
st, ev = gm3_stale.poll(t_start + 1 + P.GeminiProvider.STALE_WORKING + 1, proc_gm)
check(st["state"] == "idle" and not ev and st["note"] == "上次会话未正常收尾", "长时间等不到 complete -> 过期回落空闲")

# ------------------------------------------------------------------ live_pids
print("[Process]")
_self_name = os.path.basename(sys.executable).lower()
if _self_name.endswith(".exe"):
    _self_name = _self_name[:-4]
check(os.getpid() in P.live_pids((_self_name,)), "live_pids 按 exe 名能找到当前进程")
check(P.live_pids(("__no_such_app_agentwatch__",)) == [], "live_pids 对不存在的进程返回空列表")
check([p.key for p in P.build_providers()] == ["workbuddy", "chatgpt", "grok", "antigravity", "gemini", "cursor"],
      "面板行顺序：WorkBuddy / ChatGPT / Grok Bot / Antigravity / Gemini / Cursor（Gemini 倒数第二、Cursor 最下面）")

print("[Focus]")
import agentwatch as AW  # noqa: E402
check(AW._wake_mode("chatgpt") == "reactivate", "chatgpt 关闭到托盘后走应用激活唤醒（避免页面假死）")
check(AW._wake_mode("gemini") == "reactivate", "gemini 关闭到托盘后走应用激活唤醒（避免页面假死）")
check("gemini" in AW.LAUNCH_TARGETS, "LAUNCH_TARGETS 含 gemini 启动配置")
check(AW._wake_mode("workbuddy") is None, "workbuddy 保持 Win32 显示路径")
check(AW._hidden_main_window([]) is None, "_hidden_main_window 对空 PID 列表返回 None")
try:
    import tkinter as _tk
    _r = _tk.Tk()
    _r.title("AgentWatchSelftest")
    _r.geometry("260x80+10+10")
    _r.update()
    check(AW._hidden_main_window([os.getpid()]) is None, "可见窗口不算「关闭到托盘」")
    _hh = next((h for h, vis, ic, t in AW._window_candidates([os.getpid()]) if t == "AgentWatchSelftest"), None)
    _wr = AW._window_monitor_work(_hh) if _hh else None
    check(_wr is not None, "_window_monitor_work 能取到窗口所在显示器的工作区")
    check(bool(_hh) and AW._move_window_to_work(_hh, _wr, maximize=True) and bool(AW.user32.IsZoomed(_hh))
          and AW._window_monitor_work(_hh) == _wr,
          "_move_window_to_work 把窗口放到目标显示器并最大化（唤醒后被应用搬到别的屏时挪回来）")
    _r.withdraw()
    _r.update()
    check(bool(AW._hidden_main_window([os.getpid()])), "隐藏（withdraw）的主窗口识别为「关闭到托盘」")
    _r.destroy()
except Exception as _exc:  # pragma: no cover
    check(False, "隐藏窗口检测（Tk 不可用: %s）" % _exc)

# ------------------------------------------------------------------ clean
print()
print("ALL PASS" if ok else "SOME FAILED")
shutil.rmtree(FAKE, ignore_errors=True)
sys.exit(0 if ok else 1)
