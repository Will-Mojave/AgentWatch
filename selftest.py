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

# 第 2 轮：路由先取消、目录未同步 -> 宽限期后兜底完成
tb2 = tb + 40
append_log(logp, [route_line(tb2, "captured session route", "bbbb0002-0000-0000-0000-000000000002")], tb2)
st, ev = cx1.poll(tb2 + 0.3, proc_cx)
check(st["state"] == "working" and not ev, "第二轮路由创建 -> working")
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
append_log(logp, [route_line(tb4, "captured session route", "cccc0003-0000-0000-0000-000000000003")], tb4)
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

# ------------------------------------------------------------------ clean
print()
print("ALL PASS" if ok else "SOME FAILED")
shutil.rmtree(FAKE, ignore_errors=True)
sys.exit(0 if ok else 1)
