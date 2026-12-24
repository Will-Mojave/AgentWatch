# AgentWatch

> A lightweight floating monitor for desktop AI agents on Windows.
> It watches **WorkBuddy**, **ChatGPT (Codex desktop)**, **Grok Bot**, **Antigravity**, **Gemini** and **Cursor** in real time (rows follow this order top to bottom, with Gemini second to last and Cursor at the bottom),
> shows whether each one is running / idle / working, and pops up a completion toast
> (with a one-line summary and elapsed time) the moment an agent task finishes.

[![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11-0078D4)](#requirements)
[![Built with](https://img.shields.io/badge/built%20with-Python%203.12%20%2B%20tkinter-3776AB)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)

中文文档见 [README.md](README.md).

## Screenshots

![panel](preview-panel.png)

## How it works

AgentWatch does **not** hook, proxy, or modify any of the monitored apps. It is a pure local observer:

1. **Process sampling** — `CreateToolhelp32Snapshot` enumerates processes, `GetProcessTimes` computes per-process CPU usage. This tells whether an app is running, and gives Cursor (which keeps no local transcript) a coarse busy/idle signal.
2. **Local session parsing** — each provider tails the app's own local state files:
   - **WorkBuddy**: `~/.workbuddy/projects/**/*.jsonl` — a turn is complete when the final assistant message is followed by the `acp-terminal-state` / `context-usage` closing events; intermediate narration messages (followed by `function_call`) stay *working*.
   - **ChatGPT (Codex desktop)** — two channels:
     - *Codex mode*: `~/.codex/sessions/**/rollout-*.jsonl` — `event_msg.task_started` / `event_msg.task_complete` (summary from `last_agent_message`). Desktop 26.x still writes a rollout for every main session, but also writes separate sub-agent rollouts for auto-review (`guardian_review`: `session_meta.parent_thread_id` or `source={"subagent":...}`, `turn_attribution.turn_trigger="guardian_review"`, `turn_context.model="codex-auto-review"`), which are more active than the main one. The provider therefore tracks up to 8 recent **main-session** rollouts incrementally (byte offset + last lifecycle event per file) instead of picking the single newest mtime; liveness uses the max of appended-line timestamps, observed file growth and mtime (Windows mtime can lag on large files), and a `task_started` with 15 minutes of no activity is treated as stale.
     - *ChatGPT mode* (cloud conversations that do not write a rollout; v26+ keeps them in the cloud): the desktop main-process log `%LOCALAPPDATA%/Codex/Logs/**/codex-desktop-*.log` records a local Work session route (`prepared local Work session route conversationId=<id>`) at the start of each turn and cancels it at the end → *working*; `<id>` may be `local-chatgpt:<uuid>`, a bare cloud `<uuid>`, or `client-new-thread:<uuid>` (a `captured session route` line alone only binds the window route and does not count as working); `~/.codex/sqlite/codex.db` table `local_thread_catalog` (`source_kind='chatgpt'`) bumps `source_updated_at` with the conversation title when the reply lands → *done* + summary.
   - **Grok Bot**: `%APPDATA%/Grok Bot/sand-client-persistence/*.blob` and `*.kblob` — supports both the legacy plain JSON format and the 1.15.x kblob layout (a quoted storage key on line 1, JSON body from line 2), reading only `transcript.replicas` conversations. It selects the conversation with the newest *entry timestamp*, pairs main-agent `agent-outbound` / `toAgent` delegations with `fromAgent` replies so an intermediate "delegated" message cannot trigger completion (delegation timeout: 6 h), treats `user-form` and `widget` cards as waiting for input, ignores supervisor-report outbounds, and otherwise infers completion when assistant text has been quiet for ≥10 s and CPU has dropped.
   - **Cursor**: CPU-only heuristic (sustained ≥7% → working, ≤2% for 8 s → "probably done").
   - **Antigravity (Google)**: `~/.gemini/antigravity/conversation_summaries.db` table `conversation_summaries` — `status` is `CASCADE_RUN_STATUS_RUNNING`/`BUSY`/`CANCELING` while a turn runs; a row with `status=IDLE` but `not_fully_idle=1` (a background task / sub-agent is still running, shown as `1 task running` in the app) also counts as working, and a turn completes only when `status=IDLE` and `not_fully_idle=0`; the turn start is `last_user_input_time`; the final assistant reply is taken from `brain/<conversation_id>/.system_generated/logs/transcript.jsonl` (last `PLANNER_RESPONSE` without tool calls), falling back to the conversation title.
   - **Gemini (Google desktop app)**: `%LOCALAPPDATA%/Google/Gemini/logs/gemini.log` — the main process logs a `[turn_lifecycle]` line when the web app reports each turn: `phase and clientTools: start` → *working* (timer starts at that UTC timestamp), `complete` → *done* (deduped by completion timestamp + turn sequence). The log carries no conversation title or reply text, so the summary is a fixed "本轮回复已完成". The log is tailed incrementally by byte offset, handling partial lines and truncation/rotation (a fresh `gemini.log` is created on every app launch; an in-flight turn at rotation time is closed as done).
3. **State machine** — every provider outputs `off / idle / working / done`; the first poll only establishes a baseline, and each completion is de-duplicated by event ID, so old history never triggers a false toast.
4. **UI** — a borderless always-on-top tkinter card, a system-tray icon (pystray + Pillow), and a slide-in toast at the bottom-right of the primary work area. Per-monitor DPI aware (`PER_MONITOR_DPI_AWARE`): the panel can be dragged across monitors, rescales to the target monitor's DPI while the grabbed point stays under the cursor, and snaps inside that monitor's work area on release.

## Usage

1. Download `AgentWatch.exe` from [Releases](https://github.com/Will-Mojave/AgentWatch/releases/latest) and double-click it. No Python required.
2. Clicking anywhere on the title bar (title, status, `—`) collapses the panel into a mini pill; `✕` hides it to the system tray (monitoring continues, toasts still pop).
3. Click a tray icon to toggle the panel; right-click it for show/hide, sound, autostart, quit.
4. Click a row (or a toast) to open the corresponding app maximized in the foreground:
   - minimized → restored; hidden-to-tray → the Electron app is re-activated (its single-instance callback shows the existing window itself; an external `ShowWindow` leaves Chromium pages visually fine but frozen), then maximized. Some apps (Gemini's desktop client) move their window to the display under the mouse cursor when re-activated; because the click happens on the AgentWatch panel (which may sit on another monitor), AgentWatch records the hidden window's original monitor before waking it and moves the window back to that monitor (restore → `SetWindowPos` → maximize) if the app jumped elsewhere;
   - fully closed → launched in the background (common install paths — including versioned folders such as `%LOCALAPPDATA%\Google\Gemini\app-*\Gemini.exe` — registry `App Paths` / uninstall `DisplayIcon`, then AppID via `shell:AppsFolder`), and maximized as soon as its window appears. Waiting happens off the UI thread.

## Build from source

```bash
py build_icon.py
py -m PyInstaller --noconfirm --clean --onefile --noconsole --name AgentWatch --icon agentwatch.ico agentwatch.py
py selftest.py
```

## License

[MIT](LICENSE)
