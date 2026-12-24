# AgentWatch

> 桌面 AI 智能体悬浮监控条 —— 一块常驻桌面角落的轻量面板，实时显示 **WorkBuddy / ChatGPT（Codex 桌面端）/ Grok Bot / Antigravity / Gemini / Cursor** 是在干活、空闲还是没开；任何智能体任务一完成，屏幕右下角立刻弹出一张带**摘要 + 耗时**的通知卡片。

[![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11-0078D4)](#兼容性)
[![Python](https://img.shields.io/badge/Python-3.10%2B%20(tkinter)-3776AB)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Release](https://img.shields.io/github/v/release/Will-Mojave/AgentWatch)](https://github.com/Will-Mojave/AgentWatch/releases/latest)

简体中文 | [English](README_EN.md)

![panel](preview-panel.png)

---

## 一、它解决什么问题：工作场景

现在很多人同时开着好几个桌面智能体：WorkBuddy 在写报告、Codex（ChatGPT 桌面端）在改代码、Grok Bot 在查资料、Cursor 在跑重构、Antigravity 和 Gemini 在写代码、查资料。它们共同的痛点是——**发出指令后不知道它还在不在干、什么时候能干完，只能反复切窗口看**。

AgentWatch 面向的就是这些场景：

### 场景 1：多智能体并行，一眼看清谁在忙
同时给 WorkBuddy 和 ChatGPT 派了活，还想再开 Cursor 干点别的。看一眼悬浮条就知道：哪些在「执行中 00:42」、哪些已经空闲，不用逐个 Alt+Tab 确认。

### 场景 2：长任务跑着，人去干别的
发完任务切去看文档、回消息、开会。面板常驻置顶只占一小块；任务一结束，右下角滑出通知卡片，扫一眼摘要就知道结果值不值得马上切过去。点卡片或面板对应行，直接跳到那个应用窗口。

### 场景 3：任务在你看不见的时候完成
把面板 `✕` 藏进右下角系统托盘，程序仍在后台监控。哪怕窗口不在前台、面板被收起，完成通知照样弹出来。

### 场景 4：判断「它到底是卡住了还是还在思考」
WorkBuddy 中途会输出「我先看一下……」这类过程性说明，但那一轮并没有结束。AgentWatch 用每轮的**收尾事件**而不是「消息停顿多久」来判断，因此不会把中途说明误报成「任务完成」；同时面板上的计时器、副标题（调用工具中 / 思考中 / 输出中 / 等待你输入）能告诉你它正停在哪一步。

### 场景 5：留下工作节奏的痕迹
面板会记住每个应用最近一次完成的**时间与摘要**，空闲时也显示「最近：……」，随时能回忆「刚才那条到底给了什么结论」。

**不适合的场景**：它不代理、不拦截、不修改任何受监控的应用，也不做远程监控或多机同步；它只是**本机的一个只读观测者**。

---

## 二、功能特性

- **六应用同屏监控**：WorkBuddy、ChatGPT（Codex 桌面端）、Grok Bot、Antigravity（Google）、Gemini（Google 桌面端）、Cursor，一行一个状态（面板从上到下同此顺序，Gemini 倒数第二、Cursor 在最下面）。
- **四态展示**：`未运行` / `空闲` / `执行中 + 实时计时 + 阶段提示` / `✓ 完成 HH:MM`。
- **完成通知卡片**：右下角滑入，显示应用名、完成时间、耗时、摘要（最多两行）；点击卡片定位应用；连续完成自动排队。
- **点一下就能打开**：点击任意一行即打开对应应用并最大化置前——已最小化会还原；关闭到托盘（窗口被隐藏、进程仍在）会重新显示；后台彻底退出则自动启动并等窗口出现后最大化。等待在后台线程完成，不阻塞面板。
- **托盘常驻**：`✕` 隐藏到右下角托盘；托盘单击/双击切换面板；托盘右键菜单可显示/隐藏、迷你条模式、提示音开关、开机自启、退出。
- **迷你胶囊**：点击标题区域任意位置（标题、状态、`—`）都能收起成小胶囊，只显示「N 个执行中 / 空闲」，点一下展开。
- **界面细节**：无边框圆角卡片、置顶、可拖动并记忆位置（多显示器间可自由拖拽，跨屏自动按该屏 DPI 缩放）、执行中呼吸光环、按钮悬停高亮、每显示器 DPI 感知（本机主屏 225% / 副屏 125% 都清晰且尺寸自适应）。
- **零侵入、纯本地**：不 hook 进程、不抓包、不上传任何数据；只读各应用自己的本地会话文件 + 进程 CPU 时间。
- **单文件 EXE**：`AgentWatch.exe` 约 19 MB，内置 Python 运行时与依赖，用户机器无需安装 Python。
- **单实例**：重复启动不会出现第二个面板；离线自检脚本 `selftest.py` 覆盖所有状态迁移（140 项断言）。

---

## 三、下载与使用

### 1. 运行

到 [Releases](https://github.com/Will-Mojave/AgentWatch/releases/latest) 下载 `AgentWatch.exe`，双击运行。无控制台窗口，无需本机 Python。

也可以从源码运行（开发用）：

```bash
pip install pystray pillow
py agentwatch.py
```

### 2. 界面操作

| 操作 | 效果 |
| --- | --- |
| 拖动面板任意空白处 | 移动悬浮条；可跨显示器拖拽，跨屏时按目标显示器 DPI 自动缩放且抓住的位置不跳，松手后夹在光标所在屏幕工作区内并写入同目录 `config.json`，下次原位出现 |
| 左键点击某一行 | 打开对应应用并最大化置前：已最小化则还原；关闭到托盘（隐藏窗口）也会重新显示；应用已彻底退出则自动启动并等窗口出现后最大化（已完成通知卡片同理） |
| 点击标题区域（标题/状态/`—`） | 收起为迷你胶囊；点击胶囊恢复 |
| 点击标题栏 `✕` | 隐藏面板到右下角系统托盘（后台继续监控，完成通知照常弹） |
| 右键面板 | 菜单：提示音、开机自动启动、收起为迷你条、隐藏到托盘、回到默认位置、退出 |
| 点击托盘图标 | 切换显示 / 隐藏面板（图标可能在任务栏 `^` 溢出区里，可拖出来固定） |
| 右键托盘图标 | 显示/隐藏面板、迷你条模式、任务完成提示音、开机自动启动、退出 AgentWatch |
| 点击完成通知卡片 | 跳到对应应用窗口；卡片默认停留 7 秒，之后淡出 |

### 3. 配置与日志

- `config.json`（EXE 同目录，自动生成）：`x` / `y` 位置、`collapsed` 迷你条状态、`sound` 提示音、`toast_secs` 通知停留秒数（默认 7）。
- 开机自启：右键勾选即写入 `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\AgentWatch.vbs`，再点一次取消。
- `tray_error.log`：仅在托盘初始化失败时生成，正常不会出现。

---

## 四、工作原理

### 0. 总览

AgentWatch 是一个单进程桌面程序（Python + tkinter），内部由四层组成：

```mermaid
flowchart LR
    subgraph 系统层["Windows 系统层（只读）"]
        A1["进程列表 / CPU 时间<br/>Toolhelp32 + GetProcessTimes"]
        A2["WorkBuddy 会话<br/>~/.workbuddy/projects/**/*.jsonl"]
        A3["Codex 本地会话 rollout<br/>~/.codex/sessions/**/rollout-*.jsonl"]
        A3B["桌面端 ChatGPT 模式<br/>Codex/Logs 桌面日志 + sqlite/codex.db"]
        A4["Grok Bot 持久化<br/>AppData/Roaming/Grok Bot/.../*.blob / *.kblob"]
        A5["Antigravity 会话摘要 + 回复正文<br/>~/.gemini/antigravity/conversation_summaries.db + brain/transcript"]
        A6["Gemini 桌面端日志<br/>%LOCALAPPDATA%/Google/Gemini/logs/gemini.log"]
    end

    subgraph 采集层["Provider 层（每 450ms 轮询）"]
        P0["ProcSampler<br/>按 exe 聚合 pids + CPU 占用"]
        P1["WorkBuddyProvider"]
        P2["CodexProvider"]
        P3["GrokProvider"]
        P4["CursorProvider<br/>CPU 启发式"]
        P5["AntigravityProvider"]
        P6["GeminiProvider"]
    end

    subgraph 逻辑层["状态机（每个 Provider 各自维护）"]
        S["off → idle → working → done<br/>基线 / 去重 / 过期保护 / 摘要清洗"]
    end

    subgraph 展示层["UI 层（tkinter + pystray）"]
        U1["置顶悬浮面板 / 迷你胶囊"]
        U2["右下角完成通知卡片（队列 + 滑入淡出）"]
        U3["系统托盘图标与菜单"]
    end

    A1 --> P0
    A2 --> P1
    A3 --> P2
    A3B --> P2
    A4 --> P3
    A5 --> P5
    A6 --> P6
    P0 --> P1 & P2 & P3 & P4 & P5 & P6
    P1 & P2 & P3 & P4 & P5 & P6 --> S
    S -- "状态变化" --> U1
    S -- "完成事件" --> U2
    S -- "执行中数量" --> U3
```

核心思路：**先看进程在不在、再读它自己写的账本，最后用状态机把「过程噪声」过滤成「一次完成」**。

### 1. 进程层采样：在不在跑、CPU 忙不忙

`providers.py` 里的 `ProcSampler` 完全用 Windows API 实现，不依赖 psutil：

- `CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS)` + `Process32FirstW/NextW` 枚举全部进程；
- 对每个 PID 调 `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)` + `GetProcessTimes` 取内核态/用户态 CPU 时间；
- 两次采样之间的 CPU 时间增量 ÷ 墙钟时间 = 该进程占单核的比例（`1.0` = 吃满一个核），按 exe 名小写聚合；
- 每个应用可配置多个进程名（如 WorkBuddy 有多个 `WorkBuddy-app` 进程），pids 用于「点击行打开应用」时 `EnumWindows` 按 PID 找主窗口；窗口恢复与未运行时的冷启动详见下一节 §5。

### 2. 各应用的信号解析

六个应用的可观测性完全不同，所以每个应用一个 Provider，**能拿到显式事件的用事件，拿不到的才退回启发式**。

| 应用 | 读取的本地文件 | 判定依据 | 判定精度 |
| --- | --- | --- | --- |
| WorkBuddy | `~/.workbuddy/projects/**/*.jsonl`（取 mtime 最新的会话） | 轮次收尾事件 `acp-terminal-state` / `context-usage` | ✅ 事件级，精确 |
| ChatGPT（Codex 桌面端） | Codex 模式：`~/.codex/sessions/**/rollout-*.jsonl`（多主会话，跳过 `session_meta.parent_thread_id` / `subagent` 子会话）；ChatGPT 模式：`%LOCALAPPDATA%/Codex/Logs/**/codex-desktop-*.log` + `~/.codex/sqlite/codex.db` | `event_msg.task_started` / `task_complete`（增量按行读取）；或日志里本地 Work 会话路由的起止 + `local_thread_catalog` 的 `source_updated_at` | ✅ 事件级，精确 |
| Grok Bot | `%APPDATA%/Grok Bot/sand-client-persistence/*.blob` / `*.kblob`（含 `value.entries`） | 条目类型 + 委派/回报配对 + 条目时间戳静默 + 进程 CPU | ⚠️ 启发式 |
| Cursor | 无本地会话可读（3.x 会话在云端） | 进程 CPU 活动 | ⚠️ 纯推断 |
| Antigravity（Google） | `~/.gemini/antigravity/conversation_summaries.db`（表 `conversation_summaries`）+ `brain/<会话id>/.system_generated/logs/transcript.jsonl` | `status ∈ RUNNING/BUSY/CANCELING/PENDING`，或 `status=IDLE` 但 `not_fully_idle=1`（后台任务/子智能体仍在运行）→ 执行中；回到 `IDLE` 且 `not_fully_idle=0` → 完成，取 transcript 末条助手回复作摘要 | ✅ 事件级，精确 |
| Gemini（Google 桌面端） | `%LOCALAPPDATA%/Google/Gemini/logs/gemini.log` | `[turn_lifecycle]` 事件：`phase and clientTools: start` → 执行中，`complete` → 完成 | ✅ 事件级，精确（摘要为固定文案） |

下面逐个说明。

#### 2.1 WorkBuddy —— 用「收尾事件」区分中途说明与最终回答

WorkBuddy 的每个会话是一个 JSONL 事件流，事件类型包括：`message`（user / assistant）、`reasoning`、`function_call`、`function_call_result`、`acp-terminal-state`、`context-usage`、`ai-title` 等。

关键发现（对真实会话采样得出）：

- 助手在任务中途也会产出说明性消息（例如「我先看一下……」），它和最终回答在**字段上没有任何区别**，都是 `message / role=assistant / status=completed`；
- 真正的区别在它**后面跟的事件**：
  - 中途说明之后 0.004~0.05 秒内一定紧跟 `function_call`（模型马上调工具）；
  - 一轮结束时，最终助手消息之后会追加 `acp-terminal-state` → `context-usage` 两个收尾事件。

因此 Provider 的判定规则是（从文件尾部倒序扫描，维护 `saw_end` 标志）：

```text
扫描到 context-usage / acp-terminal-state          → saw_end = True，继续往前
扫描到 message(assistant)：
    saw_end 为真                      → 本轮「最终回答」→ 完成
    saw_end 为假（且文件里存在收尾事件）→ 中途说明 → 保持「执行中 · 思考中」
    旧格式（整段尾部没有收尾事件）      → 退回 4 秒静默防抖兜底
扫描到 message(user) / reasoning / function_call / function_call_result → 执行中
```

- **计时起点**：本轮 `user` 消息的 `timestamp`；**摘要**：最终 `output_text` 清洗 Markdown 后截取。
- **为什么不会误报**：中途说明后即使模型「思考」沉默 10 秒以上（期间没有写文件），由于它后面没有收尾事件、且文件其它位置存在收尾事件，状态仍是「执行中」，而不是「完成」。自检用例专门覆盖了「中途说明后沉默 14 秒也不误报」。
- **过期保护**：最后事件仍是进行中、但文件超过 10 分钟没更新，视为「上次会话未正常收尾」→ 回到空闲，避免崩溃残留导致永远转圈。
- 只对 20 秒内新发生的完成弹通知；基线阶段读到的历史完成只更新摘要、不弹卡片。

#### 2.2 ChatGPT（Codex 桌面端）—— 两条通道：本地 Codex 会话 + ChatGPT 云端会话

本机的 ChatGPT 桌面端实际是 OpenAI Codex 应用（`OpenAI.Codex` 商店包，进程名 `ChatGPT`）。它有两种工作模式，落盘方式完全不同，所以 `CodexProvider` 同时看两路信号：

**通道 A：Codex 模式的本地会话 rollout（`~/.codex/sessions/**/rollout-*.jsonl`）**

会话文件里有非常规整的生命周期事件：

- `{"type":"event_msg","payload":{"type":"task_started","turn_id":...}}` → 执行中，计时从该事件时间起；
- `{"type":"event_msg","payload":{"type":"task_complete","turn_id":...,"last_agent_message":"..."}}` → 完成，摘要直接取 `last_agent_message`。

桌面端新版（26.x）仍然为每个主会话写 rollout；同时它会为**自动审批 / 子智能体**另写独立的子会话 rollout（首行 `session_meta` 带 `parent_thread_id` 或 `source={"subagent":...}`，`task_started` 的 `turn_attribution.turn_trigger="guardian_review"`，`turn_context.model="codex-auto-review"`），这类文件动得比主会话还勤，必须跳过，否则会把子会话的「完成」误当成主会话状态。

所以 Provider 不再「按 mtime 只选一个最新 rollout」，而是：

1. 每次扫描取 mtime 最新的最多 8 个**主会话** rollout（先按首行 `session_meta` 过滤子会话），各自维护增量解析状态（已读字节偏移 + 最后一条主会话生命周期事件）；
2. 同一文件追加写入时只读新增字节，按行时间戳更新「最近活动时间」；
3. 只要有一个主会话的最后事件是 `task_started`/`user_message`、且最近活动（事件时间戳 / 文件增长 / mtime 取最大）在 15 分钟内 → **执行中**，计时从该 `task_started` 时间起；最近活动超过 15 分钟 → 视为异常中断，回落空闲；
4. 否则取最新的 `task_complete`：20 秒内 → **完成** + 通知；更早的只作历史摘要（不弹通知）。

> **踩过的坑：不能只看 mtime 最新的 rollout。** ChatGPT 正在研究任务时，自动审批子会话的 rollout 更新更勤，旧逻辑选中了子会话文件（里面只有一条早已结束的 `task_complete`）→ 主行显示空闲；另外 Windows 上大文件写入时 `mtime` 可能滞后于实际写入（文件在长、mtime 停在 `task_started` 时刻），所以活跃度取「新追加行的事件时间戳 / 观测到文件增长的时间 / mtime」三者最大值。`selftest.py` 里有「guardian 子会话 mtime 更新也不抢主会话」「文件增长而 mtime 冻结仍 working」「子会话完成不抢摘要/不误报」的回归用例。

**通道 B：ChatGPT 模式的云端会话（不写 rollout 的云端对话）**

新版桌面端里，ChatGPT 模式的对话内容存在云端、本地不落 JSONL，但会留下两处可靠痕迹：

1. **执行中**：桌面端主进程日志 `%LOCALAPPDATA%\Codex\Logs\YYYY\MM\DD\codex-desktop-*-<pid>-*.log` 里，每一轮对话执行时都会出现本地 Work 会话路由的起止：
   - `IAB_LIFECYCLE prepared local Work session route conversationId=<id>` → 本轮开始，进入「执行中」，计时从此行时间戳起；
   - `IAB_LIFECYCLE canceled local Work session route conversationId=<id>` → 本轮结束。
   - `<id>` 有三种形态：`local-chatgpt:<uuid>`（旧版本地会话）、`<uuid>`（云端会话的裸 UUID，26.1212 新版日志）、`client-new-thread:<uuid>`（新建会话的临时 ID）。解析时不限定前缀，按整串 ID 匹配起止。
   - `captured session route` **不算**开始执行：它只是把会话绑定到窗口路由，切换会话、点新建会话时也会出现，而且不一定有成对的 `canceled`；只有 `prepared local Work session route` 才代表实际开始跑。
   - 图片生成等长任务轮询时还会周期性写 `chatgpt_conversation_refetch_completed ... statusAfter=active-tpp-turn`，同样作为「执行中」的佐证。
   - Provider 每次只增量读取日志新追加的字节；首次发现某个日志文件时回读尾部 512 KB 重建当前仍在执行中的会话，所以即使在任务进行中才启动 AgentWatch，也能立刻显示「执行中」并在结束时正常通知。
2. **完成与摘要**：会话目录库 `~/.codex/sqlite/codex.db` 的 `local_thread_catalog` 表（`source_kind='chatgpt'`）在每轮回复落库时刷新 `source_updated_at`，并带有会话标题 `display_title`。Provider 每秒只读查询一次，发现某会话的 `source_updated_at` 变大且足够新鲜（≤30 秒）就判定完成，摘要取该会话标题（清洗 Markdown 后）。

两路信号在时间上通常差 2~4 秒：目录先刷新、路由后取消。Provider 的做法是目录先刷新时先把完成**挂起**、继续保持「收尾中」，等路由取消（或兜底宽限 5 秒）再正式报完成，这样计时完整、通知只弹一次、也不会在「已完成/执行中」之间闪烁。`event_id` 用 `会话 id + 更新时间戳` 去重；路由取消后目录迟迟不更新时，用最近会话标题兜底完成，避免卡在「执行中」。

#### 2.3 Grok Bot —— kblob 会话 + 委派配对 + 静默/CPU

Grok Bot 桌面端把会话存在 `sand-client-persistence` 目录。旧版 `*.blob` 直接是 JSON；**1.15.x 的 `*.kblob` 首行是带引号的存储 key，第二行起才是 JSON 正文**。Provider 同时兼容两种格式，并且只接受 key 中含 `.transcript.replicas.<会话 id>` 的 kblob；`roster.last-roster`、`selection.last-agent`、`weekly-usage.cache` 等元数据不会被误当成会话。正文结构是：

```json
{"schemaVersion":1,"value":{"entries":[
  {"kind":"message","role":"user","content":"...","timestampMs":1797400514924},
  {"kind":"send-message","message":{"type":"text","content":"..."},"timestampMs":1797400514252},
  {"kind":"send-message","message":{"type":"user-form","formRequest":{}},"timestampMs":1797400550000}
],"persistedAt":1797400521367}}
```

条目种类与含义：

- `message / role=user`、`user-attachment`、`message / role=assistant & isStreaming=true`、非文本卡片 → **执行中**；
- `send-message / type=text` → 助手输出（可能是流式片段、过程汇报，也可能是最终回答）；
- `send-message / type=user-form` 或 `type=widget`（带 `prompt/options` 的选择卡片）→ 空闲 ·「等待你输入」；
- `message / id=agent-outbound-* + toAgent` → 主智能体给子智能体派发任务；后续 `role=user + fromAgent` 是子智能体回报。以 agent id/name 配对，未回报期间即使主智能体已经写了「已同步」等中间说明，也保持 **执行中 · 等待 @子智能体 回报**；回报后到最终回复前显示「子智能体已回报，整理结果中」；
- `监督回报：` 开头的 outbound 只是自动监督流水，不算待执行委派，避免把已结束的自动任务重新翻成执行中。

判定规则：

1. **选会话**：扫描 mtime 在 24 小时内的 blob/kblob，检查最新 mtime 候选和缓存中的活跃会话，逐个解析出各自的「最后条目时间戳」，取时间最新的那一个。**不按文件 mtime 选**（原因见下），也不采用「任意子会话有 user 消息就优先」的跨会话聚合，以免子会话旧条目盖住主会话的真实完成。
2. **判状态**：普通执行事件超过 300 秒没更新且 CPU 低则视为异常结束；等待子智能体回报的兜底上限单独放宽到 **6 小时**，避免长任务被 5 分钟超时误杀；`user-form/widget` → 空闲·等待你输入；无未配对委派的助手文本 → 条目时间静默 ≥ 10 秒且进程 CPU 回落到 ≤ 5% 单核 → **完成**。
3. 委派和 `fromAgent` 回报都保留本轮原来的计时起点，不把耗时重置到中间事件；文本完成后超过 30 秒才首次被观测到（例如程序刚启动）→ 只作历史展示，不弹通知。

> **踩过的坑：不能信文件 mtime，也不能把「已同步」当完成。** Grok 桌面端会在后台周期性重写、同步大量旧会话；文件 mtime 和 `persistedAt` 都是「刚刚」，但 `entries` 里的时间戳可能是几天前的。主智能体委派后又会先落一条面向用户的说明，子智能体可能十几分钟后才回报。现在严格按**条目时间戳 + 同一主会话内的 toAgent/fromAgent 配对**判断，不用其它子会话的旧状态抢主会话结果。

普通工具调用没有显式的「轮次结束」事件，这部分仍属**启发式**：模型在输出一段中间文字后如果静默执行工具超过 10 秒且 CPU 很低，仍可能提前报完成；已识别的子智能体委派不受这个静默窗口影响。

#### 2.4 Cursor —— 只能靠 CPU 活动推断

经确认本机 Cursor 3.32.25 的智能体会话不在本地落盘（`state.vscdb` 里只有 UI 布局/设置，`ai-tracking` 库只记 AI 代码追踪，没有活跃任务状态）。因此 CursorProvider 只能用进程族的 CPU 活动推断：

- 指数平滑后 CPU ≥ 7% 单核 且连续 3 个采样 → **执行中**；
- 进入执行中后，CPU ≤ 2% 单核 且持续 8 秒 → **完成**，摘要固定为「Cursor 的持续活动已停止，任务可能已完成」；
- 未运行 → 未运行。

局限很明确：编译、装依赖等重 CPU 操作可能误报「可能已完成」；生成文本时若 CPU 不高也可能识别不到。阈值都在 `providers.py` 的 `CursorProvider` 类常量里，可自行调整。

#### 2.5 Antigravity（Google）—— 会话摘要库的 status 字段 + transcript 正文

Antigravity 桌面端（Antigravity Hub，进程名 `Antigravity.exe`）把每个会话的摘要写进本地 sqlite：`~/.gemini/antigravity/conversation_summaries.db` 的 `conversation_summaries` 表，每轮对话一行，关键字段：

| 字段 | 含义 |
| --- | --- |
| `conversation_id` | 会话 id（与 `conversations/<id>.db`、`brain/<id>/` 对应） |
| `status` | `CASCADE_RUN_STATUS_*`：`RUNNING` / `BUSY` / `CANCELING` 表示正在执行，`IDLE` 表示空闲/本轮结束 |
| `not_fully_idle` | `1` 表示会话尚未完全空闲：例如模型在等后台命令/子智能体跑完，此时 `status` 可能已经是 `IDLE`，但界面仍显示 `1 task running` |
| `last_user_input_time` | 本轮用户消息时间 = **轮次起点**，也用于区分同一会话的不同轮次 |
| `last_modified_time` | 本轮最后一次更新（完成时即回复落库时刻） |
| `step_count` | 本轮累计步骤数（完成时通常 ≥ 2） |
| `title` / `preview` | 会话标题（模型自动生成） |

实测一轮真实对话（18:39:23 发问 → 18:39:31 回答完）：新行出现时 `status=CASCADE_RUN_STATUS_RUNNING`、`step_count=1`、`last_modified_time = last_user_input_time`；8 秒后 `status=CASCADE_RUN_STATUS_IDLE`、`step_count=2`、`last_modified_time` 刷新为完成时刻。

判定规则（每 0.5 秒只读查询一次，数据库以 `mode=ro` 打开，不干扰应用写入）：

1. **执行中**：取 `last_modified_time` 最新、且 `status ∈ {RUNNING, BUSY, CANCELING, PENDING}` **或 `not_fully_idle=1`** 的行 → 执行中，计时起点取该行的 `last_user_input_time`；过程中 `step_count`/`last_modified_time` 变化只刷新状态，不重复通知。
   - **为什么还要看 `not_fully_idle`**：Antigravity 把工具命令放到后台执行时，模型先输出一句中间说明（如「正在排查…马上给出根因」），summary 行的 `status` 会暂时回到 `IDLE`，但 `not_fully_idle=1`，界面仍显示 `1 task running`。旧逻辑只看 `status`，此时就误判为本轮完成并弹出中间说明当摘要；必须等 `not_fully_idle` 也归零才算真正结束。
2. **完成**：跟踪中的这一行 `status` 回到 `IDLE` **且 `not_fully_idle=0`** → 本轮完成。`event_id = ag:<conversation_id>:<last_user_input_time>` 去重；耗时从用户输入时刻算到完成时刻。
3. **摘要**：读取 `brain/<conversation_id>/.system_generated/logs/transcript.jsonl` 尾部，取最后一条 `source=MODEL`、`type=PLANNER_RESPONSE`、无 `tool_calls` 的 `content`（真正的最终回答；中间带工具调用的步骤与 `GENERIC` 工具结果会被跳过），用 `clean_summary()` 清洗成一行。文件缺失/尚未落盘时退回会话标题。
4. **漏看 RUNNING 的兜底**：如果一轮对话在两次轮询之间就结束了（或只看到 `IDLE`），只要 `last_user_input_time` 变了、`step_count ≥ 2` 且 `last_modified_time` 在 30 秒内，同样计为一次完成（新出现的会话行也按这条处理）。
5. **基线 / 过期**：启动时进行中的会话（包括 `status=IDLE` 但 `not_fully_idle=1`）直接显示「执行中」但不通知，等它结束再通知；历史 `IDLE` 且 `not_fully_idle=0` 的行只展示最近标题。停在 `RUNNING` 超过 30 分钟无更新则回落空闲并提示「上次会话未正常收尾」；只有 `not_fully_idle=1` 时兜底上限放宽到 6 小时（后台任务可能长时间运行）。
6. 进程退出 → 未运行并清空跟踪状态，下次启动重新建立基线。

#### 2.6 Gemini（Google 桌面端）—— 桌面端日志里的 turn_lifecycle 事件

Gemini 桌面端（Electron 封装 `gemini.google.com`，进程名 `Gemini.exe`，装在 `%LOCALAPPDATA%\Google\Gemini\app-<版本>\`）把网页上报的每轮对话生命周期写进自己的日志 `%LOCALAPPDATA%\Google\Gemini\logs\gemini.log`（行首时间戳为 UTC）：

```text
[2026-12-22T05:36:43.619Z] [INFO] [turn_lifecycle] Received a web turn-lifecycle emit; phase and clientTools: start false
[2026-12-22T05:36:52.254Z] [INFO] [turn_lifecycle] Received a web turn-lifecycle emit; phase and clientTools: complete false
```

这是网页通过预加载脚本的 `notifyTurnLifecycle()` → IPC `gemini:notify-turn-lifecycle` 发给主进程的，只有 `start` / `complete` 两个相位（主进程收到其它相位会忽略）。判定规则：

1. **执行中**：读到 `start` → 执行中，计时起点取该行时间戳（UTC 转 epoch）；同一轮重复 `start` 不重置起点。
2. **完成**：读到 `complete` → 完成，`event_id = gm:<complete 时间戳毫秒>:<轮次序号>` 去重；耗时从 `start` 算起。
3. **摘要**：日志只带相位，不带会话标题和回复正文，摘要固定为「本轮回复已完成」。
4. **增量读取**：按字节偏移只读新增内容，保留未换行的半行等补齐；桌面端每次启动会把 `gemini.log` 轮转为 `gemini.log.1` 并新建 `gemini.log`，检测到文件变短/被替换时重建基线——若轮转前正在执行（应用被重启），把这一轮收尾为完成。
5. **基线 / 过期**：启动时回读尾部，最后是未闭合的 `start` 就直接显示「执行中」不通知，等到 `complete` 再通知；停在 `start` 超过 30 分钟无 `complete` 则回落空闲并提示「上次会话未正常收尾」。两次轮询间就结束的轮次（一次读到 `start`+`complete`）照样补报；孤立的 `complete` 不误报。进程退出 → 未运行并清空跟踪状态。

### 3. 状态机：如何把连续信号变成「一次完成」事件

```mermaid
stateDiagram-v2
    [*] --> off
    off --> idle: 进程出现 + 基线（不通知）
    off --> working: 进程出现且已在任务中（基线，计时从进行中事件起）
    idle --> working: 用户消息 / 工具调用 / 开始产出
    working --> working: 过程中（更新阶段提示与计时）
    working --> done: 检测到完成信号
    done --> working: 新任务开始
    working --> idle: 状态过期（长期无写入 / 过期文本）
    idle --> off: 进程消失
    working --> off: 进程消失
    done --> off: 进程消失
```

每个 Provider 共享 `BaseProvider` 的几条铁律：

- **基线（`started`）**：启动后的第一次 poll 只记录现场（如果当时正在执行，就把计时起点设为进行中事件的时间），**绝不**把历史完成当新完成推通知。顺带一个体验细节：基线时若最后状态是「完成」，状态记为 `idle` 并展示摘要，而不是假装「刚刚完成」。
- **事件去重**：每个完成都带唯一 `event_id`（WorkBuddy 消息 id / Codex `turn_id` / ChatGPT 云端会话 `会话 id + source_updated_at` / Grok 条目 id / Cursor 任务序号 / Antigravity `会话 id + last_user_input_time` / Gemini `complete 时间戳 + 轮次序号`），与 `last_event_id` 相同就不再触发；同一轮完成只弹一次。
- **新鲜度窗口**：只有距现在足够近的完成才弹通知（WorkBuddy/Codex ≤ 20 秒，Grok ≤ 30 秒，Gemini ≤ 30 秒），避免启动或文件同步时把旧结论当新完成。
- **过期保护**：长时间停在「进行中」但底层文件/条目早已不再更新的异常状态会自动回落为空闲并给出提示（WorkBuddy 600 秒、Codex 900 秒、Grok 300 秒 + CPU 低、Antigravity/Gemini 1800 秒；Antigravity 仅 `not_fully_idle=1` 的等待阶段放宽到 6 小时）。
- **耗时计算**：`duration = 完成检测时刻 − 本轮开始时刻`（本轮 user 消息 / `task_started` / 最后 `user` 条目 / Cursor 首次高 CPU 时刻 / Antigravity `last_user_input_time` / Gemini `start` 时间戳）。
- **摘要清洗**：`clean_summary()` 去掉代码块、Markdown 符号、链接、表格分隔行，合并换行与空白，截断到 96 字符以内。

### 4. UI 与通知层

- **渲染**：全部自绘在 tkinter `Canvas` 上（无系统控件），窗口 `overrideredirect` + `-topmost`，用 `-transparentcolor` 抠出圆角；圆角矩形由四段圆弧离散点拼成（`smooth` 多边形在 Tk 里会鼓边）。
- **DPI / 多显示器**：启动时 `SetProcessDpiAwareness(2)`（PER_MONITOR_DPI_AWARE），尺寸按窗口所在显示器的 DPI（`GetDpiForMonitor`）缩放，字体用负数字号（像素单位）。拖拽光标跨到 DPI 不同的显示器时，按新 DPI 重绘面板（清空图元原地重画、不销毁画布，避免 Tk 丢失鼠标抓取）并保持光标在窗口内的相对位置，松手时把窗口夹进光标所在显示器的工作区（支持副屏的负坐标）。位置以物理像素保存，启动时若位置不在任何显示器上则回到主屏默认位。通知卡片固定在主屏右下角，单独按主屏 DPI 缩放。
- **节奏**：采样循环 450 ms 一次（`_poll`）；动画循环 80 ms 一次（`_tick`，负责执行中光环的呼吸、托盘菜单队列处理）。
- **通知卡片**：独立无边框置顶 `Toplevel`，贴合主屏工作区右下角；160 ms 三次缓动滑入 + 透明度淡入，停留 7 秒，280 ms 滑出淡出。多条完成事件进队列依次展示。点击卡片会调用与面板行相同的打开逻辑（见下一节）。
- **托盘**：`pystray.Icon` 跑在守护线程里，菜单回调只向线程安全 `queue.Queue` 投递动作字符串（`toggle_visible` / `collapse` / `toggle_sound` / `toggle_auto` / `quit`），由 UI 线程在 `_tick` 中消费，避免跨线程操作 Tk。图标由 Pillow 程序化绘制（深色圆角方块 + 蓝色雷达环 + 绿色完成点），与 EXE 图标同源。
- **托盘降级**：如果 `pystray`/`Pillow` 缺失或初始化失败，面板功能不受影响，错误写入 `tray_error.log`。

### 5. 点击行打开应用：窗口恢复与冷启动

点击面板某一行（或完成通知卡片）会调用 `_focus_by_key(key)`，按窗口状态分三条路径：

**A. 窗口还在且可见，或是最小化到任务栏：恢复 → 最大化 → 置前**

- `EnumWindows` 枚举属于该应用所有 PID 的**顶层窗口**，不要求 `IsWindowVisible`：关闭到托盘的应用只是把主窗口 `SW_HIDE`（或 Electron 的 `win.hide()`）了，进程、窗口句柄、标题都还在；旧实现只接受可见窗口，所以关闭到托盘后点不开。实测该状态下窗口 `vis=0 icon=0 zoom=1`，矩形仍保留原位置。
- 排除 owned 窗口（`GetWindow(hwnd, GW_OWNER) != 0`，如 Grok Bot 的 `Sand`、`Grok Bot Point and Chat` 等辅助窗）、`WS_EX_TOOLWINDOW` 工具窗、过小窗口；**最小化窗口的矩形在 `(-32000, -32000)` 且尺寸只有图标大小（典型 353×56）**，所以尺寸过滤对 `IsIconic` 的窗口跳过，否则最小化窗口会被误删；隐藏且无标题的窗口也排除。
- 候选按 `(可见, 有标题, 是否最小化, 尺寸)` 排序：可见优先；都隐藏时「最小化」标记与大尺寸帮助选中真正的主窗口而不是隐藏辅助窗（例如 Tk 的 `TtkMonitorWindow`）。
- `focus_window` 依次 `ShowWindow`：已显示且非最小化的窗口直接 `SW_MAXIMIZE`；最小化到任务栏先 `SW_RESTORE`（被应用自己隐藏的窗口对 Electron 走下面的 A0），**等 200 ms 让应用处理完显示/还原、恢复渲染**，再 `SW_MAXIMIZE` 并等 80 ms 确认状态（避免「显示」与「最大化」紧挨着导致页面停在半恢复的假死状态）。置前只用 `BringWindowToTop` + `SetForegroundWindow`（失败时短暂重试），**不再对目标应用线程调用 `AttachThreadInput`**（跨进程共享输入队列会让恢复后的页面失去响应）；仅在直接置前失败时临时挂接当前前台线程兜底。

**A0. 关闭到托盘（隐藏）的 Electron 窗口：让应用自己重新显示**

实测：ChatGPT（Electron）关闭到托盘后（`WM_CLOSE` → 隐藏，`vis=0 icon=0 zoom=1`），若由外部用 `ShowWindow(SW_SHOW)` 把隐藏窗口显示出来再最大化，窗口状态一切正常（可见、最大化、拿到前台、消息泵响应 `WM_NULL`），**但页面会停在隐藏时的状态——画面正常，鼠标悬停/点击/滚动全无反应（假死）**，之后再最小化还原、改尺寸也无法恢复。原因是 Chromium 的窗口可见性由应用自己的 `show()/hide()` 驱动，外部强行显示不会让渲染器恢复。

因此 `LAUNCH_TARGETS` 给 Electron 系应用标了 `"wake": "reactivate"`（chatgpt、grok、cursor、antigravity、gemini；WorkBuddy 是 WebView2，外部 `ShowWindow` 恢复后依然可交互，保持原路径）。`_hidden_main_window` 判定主窗口处于隐藏状态（`IsWindowVisible=False`，无论隐藏前是否最小化——实测隐藏前最小化的窗口会带 `IsIconic` 标记，外部 `SW_RESTORE` 显示出来同样假死；仅最小化但可见的窗口不受影响，仍走 A 的 `SW_RESTORE`）时，`_focus_by_key` 不再直接 `ShowWindow`，而是后台 `start_reactivate`：

1. 再次激活应用（exe 或 `explorer.exe shell:AppsFolder\<AppID>`），Electron 的单实例回调（`second-instance`）会自己 `show()/focus()` 已有窗口，渲染器与输入随之恢复；
2. 轮询等待窗口自己显示出来（实测 ChatGPT 约 0.3~0.4 秒）；
3. 再 `SW_MAXIMIZE` + 置前。2.5 秒内应用没有自己显示窗口，则退回 `focus_window` 的 Win32 显示路径；
4. **唤醒后回到原来的显示器**：Gemini 桌面端在 second-instance 激活时会把主窗口搬到「鼠标光标所在显示器」（`showWindow()` 里取 `screen.getCursorScreenPoint()` → `getDisplayNearestPoint()`，与窗口当前所在显示器不同就还原、挪过去居中、更新 `windowBounds.displayId`，若原来最大化再在新屏上最大化）。点击面板时鼠标在面板所在屏上，于是从主屏关闭的 Gemini 每次都会跑到副屏全屏打开。因此 `_reactivate_worker` 在启动唤醒前先用 `_window_monitor_work()` 记下隐藏主窗口原来所在的显示器，应用显示出来后若 `_window_monitor_work()` 发现窗口换了屏，用 `_move_window_to_work()` 还原 → `SetWindowPos` 移回原显示器工作区（保留原正常尺寸居中）→ 再 `SW_MAXIMIZE` + 置前。窗口原本就在关闭时那台屏（或应用本来就原地恢复）时行为不变。

**B. 窗口不在（后台已彻底关闭，或只剩托盘进程没有窗口）：启动 → 等窗口 → 最大化**

- 找到窗口时的恢复在 UI 线程同步完成（已显示的窗口毫秒级；最小化窗口约 0.3~0.4 秒用于等待应用恢复渲染）；隐藏窗口的唤醒与找不到窗口时的启动都在后台线程完成，面板不会卡住。同一应用同时只允许一个唤醒线程，启动过程中重复点击不会重复启动。
- 若上次采样仍有该应用的进程（托盘进程、正在启动），先轮询 `live_pids()` 等 2 秒看窗口是否出现；否则调用 `launch_app(key)`：
  - 先试常见安装路径的 exe（`%ProgramFiles%\WorkBuddy\WorkBuddy.exe`、`%ProgramFiles%\Grok Bot\Grok Bot.exe`、`%LOCALAPPDATA%\Programs\antigravity\Antigravity.exe`、`%LOCALAPPDATA%\Google\Gemini\Gemini.exe` 及其版本目录通配 `app-*\Gemini.exe` 等）；
  - 再读注册表 `App Paths` 与卸载项的 `DisplayIcon`，按 exe 文件名找到实际安装位置（例如本机 Cursor 装在 `D:\Program Files\cursor\Cursor.exe`、Gemini 桌面端在 `%LOCALAPPDATA%\Google\Gemini\app-1.29.2\`，静态路径找不到也能启动）；
  - 都找不到时用 AppID 经 `explorer.exe shell:AppsFolder\<AppID>` 激活 Store 包或已注册应用（ChatGPT `OpenAI.Codex_2p2nqsd0c76g0!App`、`WorkBuddy.WorkBuddy`、`com.anysphere.sand`、`Anysphere.Cursor`、`electron.app.Antigravity`、`com.google.Gemini`）；
  - 启动子进程前清掉 `ELECTRON_RUN_AS_NODE` / `NODE_OPTIONS`：从 Electron 类应用终端启动 AgentWatch 时会继承这两个变量，导致新启动的 Electron 应用秒退。
- 启动后每 0.3 秒轮询进程与窗口，窗口一出现就恢复/最大化/置前；连续看到约 2 秒后再确认一次（应对启动画面、应用加载完成后把窗口改回默认大小或抢走焦点），最长等 25 秒。

### 6. 关键设计取舍

| 决策 | 原因 |
| --- | --- |
| 读应用本地会话文件，而不是 hook/代理 | 零侵入、不需要注入或证书；缺点是格式随版本变化，需要每个应用单独适配 |
| WorkBuddy 用收尾事件而非「助手消息后等待 N 秒」 | 模型思考可能沉默数十秒，单靠静默防抖必然误报；收尾事件是精确信号 |
| Grok 用条目时间戳而非文件 mtime | 桌面端会后台重刷旧 blob 的 mtime，mtime 不代表活跃度 |
| Cursor 坦诚用 CPU 启发式 | 本地没有任务状态可读；与其假装精确，不如在 UI、摘要文案、文档里都标注「可能已完成」 |
| 完成通知带摘要与耗时 | 不用切窗口就能判断「是否值得马上看结果」 |
| `✕` 隐藏到托盘而不是退出 | 监控工具要的是常驻；退出放在菜单里，避免误关后收不到完成通知 |
| 纯标准库 + pystray/Pillow | 核心（进程采样、文件解析、tkinter UI）零依赖；只有托盘用两个纯 Python 包，打包后全部内置进 EXE |

---

## 五、离线自检

`selftest.py` 不依赖真实应用，在临时目录里合成会话文件驱动各 Provider，验证状态迁移与通知次数：

```bash
py selftest.py
```

覆盖用例包括：

- WorkBuddy：基线不通知 / 用户消息→执行中 / 中途说明沉默 14 秒不误报 / 工具调用 / 最终回答+收尾事件→完成且只通知一次 / 耗时从本轮 user 消息起算 / 旧格式会话防抖兜底 / 进程退出→未运行；
- Codex：`task_started`→执行中；`task_complete`→完成+摘要+耗时；多会话/子会话：`guardian_review` 子会话 mtime 更新也不抢主会话、`since` 取主会话 `task_started`、首行 `session_meta` 识别子会话、文件增长而 mtime 冻结仍执行中、主会话完成后摘要取主会话且子会话不另发通知、仅 `guardian_review` 标记的子会话不误报完成；
- ChatGPT 桌面端（云端会话）：基线不通知 / 本地 Work 会话路由创建→执行中（计时从路由时间起）/ 仅 `captured` 绑定不算执行中 / 目录已刷新但路由未结束→收尾中不抢跑 / 路由取消→完成+清洗后的会话标题+耗时 / 不重复通知 / 完成态保持后回落 / 路由先取消目录未同步→宽限兜底完成 / `statusAfter=active-tpp-turn` 日志驱动执行中 / 启动时正在执行→回读日志尾部识别 / 新版日志的裸 UUID 与 `client-new-thread:` 路由 ID→执行中→完成 / 进程退出→未运行；
- Grok：旧 blob 与 1.15.x kblob 双格式 / 非 transcript kblob 忽略 / 用户消息 / 流式输出持续中 / 静默+CPU 低→完成 / `user-form`、`widget`→等待输入不误报 / 委派后的中间说明不抢完成 / 子智能体长等待不提前超时 / `fromAgent` 回报后正常收尾且计时不重置 / 监督回报不误判 / **陈旧会话刷新 mtime 不算执行中** / 按条目时间选真正活跃会话；
- Cursor：持续高 CPU→执行中；回落 8 秒→完成且标注「可能已完成」；
- Antigravity：基线不通知 / `status=RUNNING`→执行中且计时从 `last_user_input_time` 起 / 过程中不重复通知 / 回到 `IDLE`→完成+1 个通知+取 transcript 末条助手回复作摘要+耗时正确 / 同一轮不重复通知 / 完成态保持后回落 / 没看到 RUNNING 的快速完成轮次补报 / 无 transcript 退回标题 / 超过新鲜窗口不补弹 / 启动时进行中→执行中且完成后通知 / 进程退出→未运行；后台任务场景：`status=IDLE` 但 `not_fully_idle=1` 仍执行中且计时不重置 / 等待期间 `lmt` 不更新不误判完成 / 模型输出中间说明但后台工具仍 RUNNING 不当作最终回复 / `not_fully_idle=0` 后 done+通知+最终回复摘要+耗时正确 / 启动时 `not_fully_idle=1` 直接执行中且完成后通知；
- Gemini：基线不通知 / `turn_lifecycle start`→执行中且计时从该行时间戳起 / 执行中不重复通知 / `complete`→完成+固定摘要+耗时正确 / 同一轮不重复通知 / 完成态保持后回落 / 没看到 `start` 的快速完成轮次补报 / 半行日志不误判、补齐换行后才生效 / 孤立 `complete` 不误报 / 启动时进行中→直接执行中且完成后通知 / 执行中遇到日志轮转（应用重启）收尾为完成 / 长时间等不到 `complete` 过期回落 / 进程退出→未运行；
- 进程辅助：`live_pids()` 按 exe 名即时查到当前进程；查询不存在的进程名返回空列表；`build_providers()` 行顺序为 WorkBuddy / ChatGPT / Grok Bot / Antigravity / Gemini / Cursor。
- 窗口唤醒：ChatGPT、Gemini 等 Electron 应用关闭到托盘后走应用激活唤醒（避免页面假死）；WorkBuddy 保持 Win32 显示路径；隐藏（`withdraw`）的主窗口识别为「关闭到托盘」、可见窗口不算；`_move_window_to_work()` 能把被唤醒后跑到别的显示器上的窗口挪回目标显示器并最大化。

当前结果：`ALL PASS`（140 项断言）。

---

## 六、从源码运行与打包

环境：Windows 10/11 x64，Python 3.10+（官方安装版，含 tkinter）。本机开发环境为 Python 3.12。

```bash
pip install pystray pillow pyinstaller   # 运行源码只需前两个；打包需 pyinstaller
py build_icon.py                         # 生成多尺寸 agentwatch.ico（与托盘图标同源）
py -m PyInstaller --noconfirm --clean --onefile --noconsole --name AgentWatch --icon agentwatch.ico agentwatch.py
py selftest.py                           # 离线自检
```

生成物在 `dist/AgentWatch.exe`（单文件，约 19 MB）。打包后配置、日志、开机自启路径自动改为 EXE 所在目录。

---

## 七、目录结构

```text
AgentWatch/
├─ AgentWatch.exe        # 发布在 Releases 的成品（不在 git 里）
├─ agentwatch.py         # 入口：悬浮面板 / 迷你条 / 通知卡片 / 托盘 / 单实例 / 开机自启
├─ providers.py          # ProcSampler + BaseProvider + 六个应用的 Provider
├─ selftest.py           # 离线状态机自检（合成数据，不触碰真实应用）
├─ build_icon.py         # 生成 agentwatch.ico / icon-preview.png
├─ agentwatch.ico        # EXE 与托盘图标源文件
├─ 启动.bat              # 优先启动 EXE，缺 EXE 时 pyw agentwatch.py
├─ preview-panel.png     # 界面预览（悬浮面板）
├─ README.md             # 中文说明（本文件）
├─ README_EN.md          # English overview
├─ LICENSE               # MIT
└─ .gitignore            # 忽略 config.json / 日志 / 构建产物
```

核心代码规模：`agentwatch.py` 约 65 KB、`providers.py` 约 78 KB、`selftest.py` 约 47 KB。

---

## 八、兼容性

在以下版本上实测通过（Windows 11，系统缩放 225%，双屏）：

| 应用 | 实测版本 | 备注 |
| --- | --- | --- |
| WorkBuddy | 5.13.1 | 会话格式以 `acp-terminal-state` / `context-usage` 收尾 |
| ChatGPT（Codex 桌面端） | `OpenAI.Codex_26.1212.4238.0`（商店包，进程名 `ChatGPT`） | 双通道：Codex 模式跟踪多个主会话 rollout 的增量事件流（跳过 guardian_review 子会话）；ChatGPT 模式读桌面日志里的本地 Work 会话路由 + `sqlite/codex.db` 会话目录 |
| Grok Bot | 1.11.3 / 1.15.1 | 兼容旧 `blob` 与新版 `kblob`（首行 key + JSON）；按真实主智能体委派「飞牛管家」的 16:21:15 → 16:22:14 序列回放，等待回报与最终完成均正确 |
| Cursor | 3.32.25 | 仅 CPU 启发式 |
| Antigravity（Google） | 2.41.1（Antigravity Hub，语言服务器 2.35.2） | 读 `~/.gemini/antigravity` 的摘要 sqlite + brain transcript；实测一轮真实对话的 RUNNING → IDLE 迁移与摘要提取，以及 `status=IDLE + not_fully_idle=1`（`1 task running` 后台任务等待）仍判执行中 |
| Gemini（Google 桌面端） | 1.29.2（`app-1.29.2`，进程名 `Gemini`，日志 `logs/gemini.log`） | 读 `turn_lifecycle` 的 `start` / `complete`；按真实日志回放 13:36:43 → 13:36:52 一轮，状态与耗时一致 |

应用升级后若修改了本地会话格式或进程名，需要同步调整 `providers.py` 中对应 Provider 的解析（WorkBuddy `_parse`、Codex `_event_of_line` / `_seed`、Grok `_parse_file`、Cursor 阈值常量、Antigravity `_read_rows` / `_final_text`、Gemini `_parse_line`）。进程名在各类的 `proc_names` 里。

---

## 九、隐私

- 所有数据都来自本机文件与进程 API，**程序没有任何网络请求代码**，不收集、不上传任何内容。
- 读取的会话内容只用于：判断状态、在通知/面板上显示一行摘要。
- 不在本地额外保存会话内容；`config.json` 只存窗口位置、折叠状态、提示音和通知时长。
- 摘要只在本机窗口里渲染，程序退出即释放。

---

## 十、已知限制

- **Grok Bot、Cursor 的完成属于推断**：Grok 普通回复依赖静默 10 秒 + CPU 回落；已识别的子智能体委派用 `toAgent/fromAgent` 配对保持执行中，但仍没有公开的显式轮次结束事件。Cursor 只靠 CPU。WorkBuddy、ChatGPT、Antigravity、Gemini 是事件级精确判定。
- **Grok Bot 依赖内部持久化格式**：已适配 1.11.3 的 `blob` 和 1.15.1 的 `kblob`（首行 key + 正文 JSON、`transcript.replicas`、`agent-outbound` / `fromAgent`）；应用升级若更改 key、条目字段或委派语义，需要同步调整 `GrokProvider._parse_file`，读不到时回退为运行/空闲，不误报完成。
- **Gemini 桌面端依赖主进程日志的 turn_lifecycle 行**：行里只有相位（`start` / `complete`）和时间戳，没有会话标题和回复正文，所以完成摘要固定为「本轮回复已完成」；日志格式、路径或轮转策略若被 Google 改动，需同步调整 `GeminiProvider._parse_line`（读不到日志时只显示运行/空闲，不误报）。
- **Gemini 桌面端重新激活时会跟随鼠标光标所在显示器**：这是应用自身行为；AgentWatch 从面板唤醒它时会记下关闭前窗口所在的显示器并把窗口挪回去（见 §5 A0 第 4 条）。若直接用桌面快捷方式再次启动 Gemini，它仍会按自己的规则把窗口放到光标所在显示器。
- **ChatGPT 本地 rollout 依赖会话文件里的生命周期事件（`task_started` / `task_complete`、首行 `session_meta`、`turn_attribution`）**：这些是 Codex 内部格式，升级后字段可能变化；已按 26.1212 适配，读不到时只显示空闲/历史摘要，不误报。
- **ChatGPT 云端会话依赖桌面端内部日志与本地会话目录**：这些不是公开接口，OpenAI 更新桌面端后字段/路径可能变化（已按 26.1212 适配，并提供「日志缺失时只靠会话目录刷新报完成」的降级路径）；若未来完全改动，回退为只显示空闲、不误报。
- **Antigravity 依赖本地摘要库与 brain transcript 的内部结构**：`conversation_summaries.db` 的 `status` / `not_fully_idle` / `last_user_input_time` 与 `brain/.../transcript.jsonl` 都不是公开接口，Google 更新 Antigravity 后可能变化（已按 2.41.1 适配并实测，含 `not_fully_idle` 后台任务等待场景）；读不到数据库时只显示运行/空闲不误报，取不到 transcript 时退回会话标题。
- **只跟踪每个应用当前最活跃的一个会话**：同一应用同时开多个并行会话时，只反映最近活跃的那个。
- **自动启动依赖已知安装位置 / 注册表 / AppID**：点击打开未运行的应用时，按常见安装路径、注册表 `App Paths` 与卸载项 `DisplayIcon`、应用 AppID 依次尝试。若应用装在非常规位置且没有注册表记录或 AppID（极少见），点击无法启动它（已在运行或托盘中的窗口不受影响，仍可恢复）。
- **通知固定在主屏工作区右下角**（按主屏 DPI 缩放）；面板可拖到任意显示器并按该屏 DPI 自适应，位置以物理像素记录在 `config.json`。
- **WorkBuddy 旧版格式**（尾部无收尾事件）退回 4 秒防抖，可能被很长的思考停顿误触发一次；新格式不受影响。
- 只支持 Windows（依赖 Toolhelp32、GetProcessTimes、`-transparentcolor` 等 Windows 特性）。

---

## 十一、Roadmap 思路

- 增加「勿扰时段 / 仅后台通知」开关；
- 完成通知支持原生 Windows Toast（而非自绘卡片）；
- 为 Cursor 寻找更可靠的本地信号（如扩展端事件、窗口标题状态）替代 CPU 推断；
- 多会话聚合视图与当日完成历史列表。

---

## License

[MIT](LICENSE) © 2026 Will-Mojave
