# Open-RealtimeASR-UI 存量代码梳理与改造路线（v1.2.0）

> 本文是只读梳理的产物，不包含任何代码改动。基线：`main` @ `6d3b1d0`（1.2.0）。
> 引用格式为 `文件:行号`，行号以该提交为准。
> 用途：为「先梳理现有代码，再逐步优化」确立事实底座与分阶段施工单。

---

## 0. 一句话结论

代码分层本身是**健康**的（asr / audio / input / hotkey / postprocess 都不反向依赖 core 与 ui，没有任何循环导入导致的启动问题），
真正的存量包袱集中在四处：**① 设置窗口是"一个类装下整个后台"（4839 行 / 168 个方法）**、
**② `VoiceApp` 是 62 个字段的上帝对象，被 4 个模块以 `app` 入参共享私有状态**、
**③ 5 套手写 WebSocket 客户端没有任何公共骨架，靠隐式鸭子契约协作**、
**④ 配置写入散落 5 个模块、每次保存逐字段重写 YAML**。

改造应走"**先立边界与安全网，再逐块搬运**"，单点最大风险不在任何单个文件，而在 **`stop_session` 的多线程停机语义**（6 个布尔标志组合决定结果丢不丢、字上不上屏）。

---

## 1. 规模与构成

Python 合计 36 998 行（`asr_voice/` + `scripts/`）。

| 包 | 行数 | 占比 | 主要文件 |
|---|---:|---:|---|
| `ui/` | 13 720 | 37% | `settings_dialog.py` 4 839 / `floating_bar.py` 2 240 / `bar_widgets.py` 1 308 / `settings_widgets.py` 807 / `settings_styles.py` 796 / `context_menu.py` 618 |
| `core/` | 7 485 | 20% | `app.py` 2 339 / `dialog.py` 1 370 / `asr_pipeline.py` 796 / `settings_handlers.py` 736 / `voice_command_handlers.py` 499 / `llm_replace.py` 369 |
| `asr/` | 6 567 | 18% | `doubao_dialog.py` 894 / `qwen_dialog.py` 714 / `tencent` 696 / `xfyun` 694 / `funasr` 691 / `hermes_client` 677 / `volcengine` 586 / `aliyun` 499 / `qwen3` 436 |
| `i18n/` | 2 393 | 6% | `en.py` 1 140 + `zh.py` 1 123，各 **1 034 条**词条 |
| 顶层模块 | 2 030 | 5% | `steam_integration.py` 864 / `workshop.py` 596 / `main.py` 251 |
| `config/` | 1 589 | 4% | `loader.py` 1 285 / `defaults.py` 304 |
| `audio/` | 747 | 2% | `playback` 220 / `media_pause` 216 / `vad` 126 / `ui_cues` 88 / `capture` 97 |
| `input/` | 746 | 2% | `injector.py`（单文件） |
| `hotkey/` | 638 | 2% | `native` 383 / `hold` 107 / `listener` 103 / `probe` 45 |
| `postprocess/` | 517 | 1% | `llm_corrector` 304 / `openai_client` 126 |

并发原语密度（全仓 grep 计数）：`Thread(...)` **39 处**、`QTimer(...)` **28 处**、`Signal(...)` 定义 **61 个**、`.connect(` **208 处**。
这是一个"事件 + 线程 + 定时器"高度密集的实时应用，任何重构都必须先回答"这段代码跑在哪个线程"。

---

## 2. 模块边界与依赖方向

### 2.1 事实：分层是干净的

grep 全仓 `from ..core` / `from ..ui` 的结果：

- `asr/` → **0 处**引用 `core` 或 `ui`。协议层只依赖 `websockets` / `numpy` / 标准库 / `i18n`。
- `audio/`、`input/`、`hotkey/`、`postprocess/` → **0 处**引用 `core` 或 `ui`。它们是纯能力层。
- `ui/` → `core`：`bar_widgets.py:23`、`floating_bar.py:30`（引 `core.dialog` 的 `DIALOG_UI_STATES/ROLE_*`）、`context_menu.py:26,516,546`、`history_window.py:38`、`settings_dialog.py:58`（`core.elevation`）、`settings_dialog.py:2140,2190,4610,4831`（`core.voice_commands` / `core.custom_phrases`）。
- `core/` → `ui`：`asr_pipeline.py:18`（引 `ui.floating_bar` 的 `UI_IDLE/UI_LISTENING/UI_RECOGNIZING`）、`app.py:34`（`FloatingBar`）。

结论：**包级别存在 `core ⇄ ui` 双向依赖**。它今天不炸，是因为 `core→ui` 只发生在 `asr_pipeline` 顶部取三个字符串常量、且所有重模块都在函数内延迟导入（`app.py:18-19` 有明确注释说明这项约定）。这条线是所有"分层整洁"说法里唯一的破口。

```
            ┌──────────────┐        ┌──────────────┐
            │      ui/     │◄──────►│     core/    │
            │ 13 720 行    │  双向   │  7 485 行    │
            └──────┬───────┘        └──────┬───────┘
                   │                       │
                   │  ┌────────────────────┴───────────┐
                   │  │                                │
            ┌──────▼──▼────┐   ┌──────────┐   ┌────────▼─────┐
            │   config/    │   │  i18n/   │   │    asr/      │
            │ 1 589 行     │   │ 2 393 行 │   │  6 567 行    │
            └──────┬───────┘   └──────────┘   └──────────────┘
                   │
   ┌───────────────┴──────┬───────────┬────────────┬──────────────┐
   │ audio/  input/       │ hotkey/   │ postprocess│ steam_integration
   │         (746)         │  (638)    │   (517)    │ / workshop
   └──────────────────────┴───────────┴────────────┴──────────────┘
        ↑ 以上四包不依赖 core/ui（干净的能力层）
```

### 2.2 `config/loader.py` 不止是 loader

1 285 行里混了五类职责：

| 职责 | 代表函数 | 行号 |
|---|---|---|
| 默认值合并 / 类型强转 / 迁移 | `load_config`、`_coerce_types`、`_migrate_legacy_*` | 206-498 |
| 校验（手写 if 链，无 schema） | `validate_config` | 271-431 |
| **行级 YAML 打补丁 + 回读校验** | `update_config_field`、`_update_config_field_locked`、`_update_nested_field`、`_write_and_verify` | 887-1163 |
| **业务策略**：引擎可用性判定 / 离线回落 / 偏好恢复 | `is_configured`、`funasr_available`、`engine_group_configured`、`enforce_offline_engine`、`restore_preferred_engine` | 536-648, 1205-1285 |
| **协议细节**：对话凭证解析、WS URL 拼接 | `resolve_dialog_credentials`、`build_qwen_ws_url`、`dialog_asr_engine` | 650-830 |

`build_qwen_ws_url()`（loader.py:676）属于 asr 协议知识，却住在 config 里；`enforce_offline_engine()` 属于发行策略，却决定"哪家引擎能用"。这让"改配置"和"改业务"在同一个文件里发生。

---

## 3. 五条关键调用链

线程标注：`[主]` = Qt 主线程，`[热键]` = keyboard/native 热键线程，`[音频]` = PortAudio 回调线程，`[asyncio]` = 各客户端的 loop 线程，`[inject]` = 注入器 worker，`[bg]` = 其它后台线程。

### 3.1 点按录音主链（最高频路径）

```
[热键] HotkeyListener._on_hotkey (hotkey/listener.py:98)
   → VoiceApp._on_toggle (app.py:1081)            唤出悬浮条 / 对话互斥判断
   → [bg] Thread("toggle") → _toggle (app.py:1106) 持 self._lock 取反状态
   → asr_pipeline.start_session (asr_pipeline.py:62)
        ├ is_configured 门禁 → 未配密钥直接 emit 错误并 return
        ├ new VAD；create_asr 按 engine 造客户端 (asr_pipeline.py:443)
        ├ ui_cues.play_start（同步，避开被麦克风收音）
        ├ ensure_capture → AudioCapture.start (audio/capture.py:43)
        ├ media_pauser.engage（SMAPI 暂停 / WASAPI 静音）
        └ [bg] Thread("asr-connect") → connect_asr_worker：asr.start() 阻塞至多 15s，瞬时超时重试 3×2s
[音频] AudioCapture._callback (capture.py:92)
   → on_audio_block (asr_pipeline.py:649)
        ├ 预滚 deque 追加 / 流健康时间戳
        ├ 硬超时(60s) / 静音自动停止 → [bg] session_stop_from_audio
        ├ 底噪校准（前 1s 只采样不喂 VAD）
        ├ VAD.feed 事件 → 电平/识别态信号
        └ send_audio_with_buffer → asr.send_audio（未连上则进 _pending_audio，上限 200 块）
[asyncio] 客户端回调 → app._on_asr_result (app.py:1209)   ← 全系统十字路口
        ├ 中间帧：text_updated 信号 + 逐字注入 injector.inject(is_final=False)
        └ FINAL：命令路由 → text_updated → inject_requested 信号
[主] _on_inject_requested (app.py:1300)
        ├ wait 模式 → 只进 LLM 修正队列
        ├ 否则 injector.inject(is_final=True)  [+ LLM feed]  [+ history.add]
[inject] injector worker (input/injector.py)：剪贴板粘贴 / 逐字 SendInput / 退格重写
```

`_on_asr_result` 承担：长按收尾缓冲、丢弃判定、超时计时刷新、悬浮条文本、命令待命、逐字注入、命令路由、平台统计、注入提交、LLM 分发、历史写入。**这是"改动最容易产生连锁回归"的单个函数**。

### 3.2 长按说话（第二套状态机，与主状态机并行）

`HotkeyListener(on_press=...)` 取代 `on_trigger`（`hotkey/listener.py:99`）→ 热键线程 `hold_press_requested.emit()` → `[主] _on_hotkey_press`（app.py:823）→ `HoldTracker` + `QTimer` 每 `hold_poll_ms` 采样物理键（`probe.is_key_down`）→ `ACTIVATE` 起录音 / `END` 收尾 / `DISCARD` 轻点。

长按期间还要处理：`_hold_owns_session`（会话归属）、`_hold_pending_start`（延后 toggle 未落地）、`_hold_llm_collect`（松手后 300ms 收尾窗口）、与对话态的分流（`_on_hotkey_press` 先问 `dialog.is_active()`）。
`app.py:907-1077` 这 170 行是"双状态机 + 双模式 + 收尾窗口"的叠加区，任何改动都要对照 `PENDING_START_CLEANUP_MS`/`HOLD_LLM_COLLECT_MS` 两个窗口语义。

### 3.3 LLM 修正替换

`final` 上屏后 → `corrector.feed(text, requested_at)`（`postprocess/llm_corrector.py`，后台线程）→ 回调 `llm_replace.on_llm_corrected`（core/llm_replace.py:57）入队 `_pending_llm_replace` → `llm_replace_requested` 信号 → `[主] do_llm_replace`（:104）逐条执行。

每条 job 要过 5 道闸：会话序号（`seq != _session_seq`）、新句检测（`_last_final_at`）、前台窗口一致性（`_inject_hwnd`）、真打断标记（`_session_interrupted`）、命令复检（`voice_commands.detect_prefix`）。失败路径一律"保留原文 + 补记历史"，设计是扎实的，但**五道闸的判定顺序与组合没有单测保护**。

### 3.4 语音对话（并行第二套音频栈）

`dialog_hotkey` → `DialogController.toggle`（core/dialog.py:175+）→ `[bg] _start_worker` 造 client（豆包 S2S / Qwen-Audio / Hermes 组合）+ **自己的** `AudioCapture` + `AudioPlayer`（不复用输入模式的采集与预滚）→ client 事件 `[asyncio]` 回调 → `_handle_event`（:355）把厂商事件翻译成中立事件（`asr/dialog_events.py`）驱动 5 态机 → `dialog_turn/state_changed/level_changed` 信号 → `FloatingBar._on_dialog_turn`（floating_bar.py:1382）渲染。

对话层额外自持：barge-in 音频闸门、半双工上行闸门 + 防回声尾静默期、文本匀速揭示定时器（100ms）、排空轮询（50ms）、耳机提示、dialog_id 跨进程续接。**注意 head 注释明确写了"三处刻意不绕主线程"**（dialog.py:4-6），这是刻意的性能取舍，不是遗漏。

### 3.5 配置写入 → 热加载（改一个字段要穿过整条链）

```
[主] 设置页/右键菜单 → update_config_field(逐字段) → config.yaml
   → QFileSystemWatcher.fileChanged (app.py:1577)
   → 300ms 防抖 QTimer → _on_config_changed (app.py:1599)
        ├ 重新 get_config_unchecked（整体替换 self.cfg）
        ├ 热键按需重建（on_press 是构造期定死的，必须重建）
        ├ injector 参数、删除键监听、LLM 修正器、命令/对话热键
        ├ 引擎类型/模型变更 → FunASR 预热重启（带代号去重 + 180s 看门狗）
        ├ 主题/颜色/不透明度/字体
        └ 悬浮条 set_full_config + set_hint
```

一个设置页保存会触发**约 126 次** `update_config_field`（`_FIELDS` 67 + `_ADVANCED_FIELDS` 59 个字段），每次都是"读全文 → 正则替换 → 写 tmp → `os.replace` → 写 `.bak` → 回读校验"。防抖 300ms 是必要的补丁，但代价是：**保存期间进程可能正在被另一个字段的写入打断**，且回滚路径（`_write_and_verify`）失败只返回 `False`。

### 3.6 退出链

`_on_exit` → `_cleanup`（app.py:2231，约 20 个收尾步骤）→ `hard_exit.arm_exit_watchdog`（15s 看门狗）→ `main()` 收口 `hard_exit.finish_and_terminate` → `TerminateProcess`。
放弃解释器收尾是**正确的工程决策**（Qt/torch/steam_api 任一 DLL detach 卡死即退不掉），但它带来一个隐性约束：**`_cleanup` 里任何一步阻塞超过 15s 都会被硬切**，所以"新增收尾动作"必须评估耗时（`elevation`、`media_pauser.resume`、`dialog.shutdown` 都在这条路径上）。

---

## 4. 技术债与高风险点

按"改动后可能造成用户可感知故障"排序，不按代码丑陋程度排序。

### A 类：正确性 / 稳定性（必须先处理或必须加护栏）

**A1. 停机语义由 6 个布尔标志组合决定。**
`_discard_results`、`_session_interrupted`、`_auto_stop_pending`、`flush_on_stop`、`asr.sync_stop_flush`、`asr.flush_tail_on_stop`（`asr_pipeline.py:323-419`）。
停会话有 5 个入口：热键 toggle 线程、音频回调线程（硬超时/静音超时）、删除键监听线程、点击打断线程、退出路径。全部靠 `self._lock` + `state` 二次确认串行化。
后果：同一段"停止"代码要在"云端不冲刷 / FunASR 同步冲刷 / 腾讯 preview 冲刷 / 用户真打断 / 自动停止"五种语境下都正确，注释密度极高（`asr_pipeline.py:327-347` 一段注释解释 3 个分支）。**这是全仓最脆弱的地方，也是最该先建护栏的地方。**

**A2. 音频回调没有异常隔离。**
`capture.py:92-97` 直接 `self.on_block(indata.copy())`，`on_audio_block`（`asr_pipeline.py:649`）里做 VAD、信号 emit、`send_audio`。任一层抛异常都会穿出 PortAudio 回调，录音链路静默死掉，用户只看到"按了没反应"。**这是投入最小、收益最大的一个修复点。**

**A3. 线程亲和性靠"记住"而非"约束"。**
跨线程建 `QTimer` 会拿到永不触发的定时器，代码已用三处信号规避：`hold_press_requested`（app.py:105）、`_drain_poll` / `_reveal_poll` / `_hold_press_queued`（dialog.py:197-204）。
但这是**约定**：39 处 `Thread(...)`、28 处 `QTimer(...)`，新增功能时没有任何机制拦住"在热键线程里 `QTimer(self)`"。这类 bug 表现为"偶发、只在长按/对话时出现"，极难排查。

**A4. 5 套 WS 客户端无公共骨架，契约靠隐式鸭子类型。**
公共面（构造函数参数、`on_result/on_error/on_state/on_progress`、`start/stop/send_audio/is_connected/state`）在 5 个文件里各写一遍：

| 客户端 | 常量块 | 启动等待 | 停止等待 | 备注标记 |
|---|---|---|---|---|
| `aliyun_realtime.py` | :28-36 `SLICE_*`/`STATE_*` | `future.result(15)` :451 | `result(5)` :496 | — |
| `tencent_realtime.py` | :34 起 | :656 `15` | :693 `7` | `flush_tail_on_stop` |
| `xfyun_realtime.py` | 同构 | :545 `15` | :588 `5` | 标准版/大模型版双实现 |
| `volcengine_realtime.py` | 同构 | :545 `15` | :583 `5` | resource_id 运行时合成 |
| `qwen3_realtime.py` | :30-37 | :393 `15` | :433 `5` | — |
| `funasr_realtime.py` | — | 非 WS（本地） | — | `sync_stop_flush = True`、`end_segment()` |

而 `app._on_asr_result` 把 **`tencent_realtime` 当规范源**导入 `SLICE_*`（app.py:1210），`asr_pipeline.py:390` 又用裸字符串 `"connecting"` 判状态。**同一个契约有三个事实来源。**

**A5. 设置保存 = 126 次整文件重写。**
`settings_dialog._save`（:4738-4839）遍历 `_widgets` 逐字段 `update_config_field`；`loader._update_config_field_locked`（:945-1059）每次都读全文+正则+原子写+回读校验，`_update_nested_field`（:1062-1163）还要自己实现缩进敏感的 YAML 块定位。
已知症状（代码注释自述）：设置页保存"会逐字段写 30+ 次，每次完整热加载会卡死主线程"（app.py:456-457）。行级补丁对用户手改格式敏感，靠"写后回读 + 不符回滚"兜底（`_write_and_verify` :887），失败即"保存静默失败"。

**A6. 单实例名硬编码两份。**
`app.py:249` `_INSTANCE_KEY = "openrealtimeasr-ui-single-instance"` 与 `elevation.py:22-25` `_INSTANCE_PIPE = r"\\.\pipe\openrealtimeasr-ui-single-instance"` 是"必须手工保持一致"的双份定义（elevation 里已加注释提醒）。改名漏改一处 → **提权接管/二开唤醒静默失效**。

**A7. 注入器与"删除键打断"互锁。**
`injector.py` 承担 ctypes Win32 全家桶（完整性级别 `_current_integrity_level` :170、前台窗口 `_foreground_pid_name` :98、`SendInput`、剪贴板、合成键抑制 `SYNTHETIC_INPUT_GUARD_S = 0.5` :32）。
删除键打断有"钩子 + 25ms 轮询"双路径（app.py:591-663），必须靠 `injector.synthetic_input_active()` 区分合成键与真键。**任一侧的时序调整（注入节流、guard 时长、轮询间隔）都会让另一侧出现"自己把自己打断"或"删不掉"的偶发故障。**

### B 类：结构性（决定后续迭代速度）

**B1. `settings_dialog.py`：168 个方法一个类。**
一个 `SettingsDialog` 同时承担：表单渲染（`_make_row` :2568 / `_make_widget` :4591 / `_build_group` :2647）、页面与导航（`add_page` 内嵌函数 :1494、`_build_page` :1896）、搜索索引（`_run_search` :2340 / `_goto_search_result` :2400）、自绘无边框窗口（`showEvent/eventFilter/_edge_at` :1787-1865、`_themed_shell` :4314）、主题与 QSS（`_settings_qss`）、创意工坊（`_build_workshop_card` :3497 → `_unsubscribe_worker` :3812，约 700 行 + 7 个后台线程）、Steam 云状态（:3279-3497）、引擎排序拖拽（:2785-3100）、Prompt 编辑器（:3107-3151, 4443-4562）、LLM/对话连通性测试（4 个 worker 线程 :3955, 4207, 4257）、管理员启动行（:3151）、日志查看（:2479）。

**可取之处**：字段是**表驱动**的（`_FIELDS` 67 项 + `_ADVANCED_FIELDS` 59 项，7 元组：段/键/标签/控件/参数/说明/提示），加字段只改表。这是资产，改造时应保留这套表，而不是推翻重写。

**B2. `VoiceApp` 是 62 个字段的上帝对象，拆分只是"文件级"。**
`asr_pipeline`（81 处 `app._*`）、`llm_replace`（37）、`settings_handlers`（43）、`voice_command_handlers`（42）都以 `app` 为参数读写私有属性，另有 58 处 `getattr(app, ...)` 兜底。
这是"**用函数 + 入参对象代替类**"的折中：比 2 339 行单文件好，但边界仍未建立——`app` 的字段语义、线程归属、生命周期散在 5 个文件里。

**B3. UI 状态字符串跨层定义。**
`UI_IDLE/UI_ARMED/UI_LISTENING/UI_RECOGNIZING/UI_ERROR` 定义在 `ui/floating_bar.py:113-117`；对话 UI 态 `DIALOG_UI_*` 定义在 `core/dialog.py:63-71`；`core/asr_pipeline.py:18` 反向 import `ui.floating_bar` 的常量。
两种状态词的归属正好相反 → **core 依赖 ui、ui 依赖 core 同时成立**。

**B4. 配置写入没有单一入口。**
`update_config_field` 的调用点分布在 `core/app.py`、`core/settings_handlers.py`（33 处）、`core/voice_command_handlers.py`、`ui/floating_bar.py`（3 处，:1560/:1574/:1589 直接写 `interrupt_on_click` 等）、`ui/settings_dialog.py`（8 处）。
没有"写-应用-回滚"的事务边界：写盘成功但热加载失败、写盘部分成功的语义都靠调用点各自处理。

**B5. i18n 与控件取值反向耦合。**
`_save` 对 `QComboBox` 用**显示文本反查原值**：`next((v for v, key2 in labels.items() if t(key2) == value), value)`（settings_dialog.py:4803-4812）。也就是说"改一句中文词条"就可能让某个字段写错值。
`_COMBO_LABELS`（:112-210）要求每个 combo 字段手工登记 i18n 键，与 `t()` 的 953 处调用点一起，构成了"文案即协议"的隐性依赖。
i18n 本身质量不错：zh/en 各 1 034 条**完全对齐**（无单边缺词条），`t()` 三层兜底，且有"导入期不得求值"的明确禁令（i18n/__init__.py:4-9）。**问题不在 i18n 模块，在 UI 拿文案当值用。**

**B6. 无自动化测试，且代码注释引用了不存在的测试。**
`pyproject.toml:20` 提到 `tests/test_version.py`，仓库无 `tests/` 目录。但源码里多处注释引用具体用例名：`app.py:1038`（`tests/test_i18n.py` 的 `NoShadowingOfTranslationHelperTest`）、`dialog.py:179`（`tests/test_dialog_controller.py`）、`app.py:621`（"测试里的轻量假 app（VoiceApp.__new__）"）。
说明测试曾经存在或在私有仓，**当前公开基线没有任何回归防护**——这直接决定了改造必须"小步 + 可手工验证"。

### C 类：可延后（知道就行，别现在动）

- **C1** 两套主题机制并存：`ui/theme_features/`（内置 celtic/cyberpunk）+ `themes/`（外部 YAML 包 + `feature.py`）。
- **C2** 全仓 `getattr(cfg.x, "y", default)` 防御式读取密集（`app.py`、`asr_pipeline`、`settings_handlers` 普遍如此），根因是配置无 schema/无类型约束；这是"没有测试"下的合理自保，不宜一次性清理。
- **C3** 语音命令默认触发词在 `app.py:61-62` 与 `config/defaults.py` 手工同源（代码已注明"走 i18n 会与配置文件默认值不一致"）。
- **C4** `steam_integration.py`(864) + `workshop.py`(596) 是发行渠道专属，非核心链路；只在发行构建生效，改动收益低、验证成本高（需要 Steam 客户端）。
- **C5** `logging_setup.py` / `msgbox.py` / `paths.py` 小而稳，无需动。

---

## 5. 分阶段改造清单（小步 / 可回滚 / 带验证）

原则：
1. **每项独立可回滚**（一次提交一件事，不夹带）；
2. **先加护栏再搬代码**（没有测试的情况下，护栏就是唯一的安全网）；
3. **只做"搬运 + 收口"，不做"重写 + 重新设计"**；
4. Windows 沙箱外无法运行，所有验证都必须是"可手工执行的清单 + 可静态检查的断言"。

### P0：先做（低风险、高收益、不改变对外行为）

| # | 事项 | 影响范围 | 做法 | 验证方式 | 回滚 |
|---|---|---|---|---|---|
| P0-1 | **音频回调异常隔离** | `audio/capture.py:92`、`core/asr_pipeline.py:649` | `_callback` 内 `try/except Exception` + 限流日志（同类异常 5s 一条）；`on_audio_block` 入口同兜底 | 手工：正常录音不受影响；临时在 `on_audio_block` 插入 `raise`，确认录音不中断、日志有记录且被限流 | 单文件回退，无状态残留 |
| P0-2 | **协议常量归位** | 新建 `asr/protocol.py`（或复用 `asr/dialog_events.py` 风格）；改 `aliyun/tencent/xfyun/volcengine/qwen3` 的常量块；`app.py:1210` 改导入源 | `SLICE_*`、`STATE_*` 各只定义一次，其余模块 import；**先只挪常量，不动任何逻辑** | `grep -rn "^SLICE_\|^STATE_" asr_voice/asr` 应只剩 1 处定义；`python -c "import asr_voice.asr.protocol"`（Linux 可跑）；手工录音一轮 | 纯常量搬运，逐文件可回退 |
| P0-3 | **单实例名单一来源** | `core/elevation.py:22-25`、`core/app.py:249` | 抽 `core/instance.py` 或让 elevation 从 app 常量派生（避免 import 环：放独立模块最稳） | 手工：双击二次启动（唤出已有实例）、提权重启（`--replace` 接管）、`--hidden` 静默退出三条路径 | 单文件回退 |
| P0-4 | **UI 状态常量下沉** | 新建 `ui/states.py`；改 `floating_bar.py:113-117`、`asr_pipeline.py:18`、`dialog.py:63-71` | **先只做"搬运 + re-export"**：`floating_bar` 继续导出同名常量（`from .states import UI_IDLE` 再 re-export），调用点一行不改 | `from asr_voice.ui.floating_bar import UI_IDLE` 仍可用；全仓 grep 无未定义引用；启动一次看悬浮条状态切换正常 | 保留 re-export 即可随时回退 |

> P0 完成后收益：消除 2 个"静默失效"级隐患（音频回调、单实例名），并让 `core→ui` 的依赖只剩一处需要收口。

### P1：接着做（结构收敛，每项一个独立提交）

| # | 事项 | 影响范围 | 关键步骤 | 验证方式 | 前置条件 |
|---|---|---|---|---|---|
| P1-1 | **配置写入批量接口** | `config/loader.py` + `settings_dialog._save` | 新增 `update_config_fields(pairs: dict) -> int`：一次读、内存内逐字段替换、一次原子写、一次回读校验、失败整体回滚；`_save` 改用它；**旧单字段接口保留**（菜单路径仍在用） | 保存前后 `diff config.yaml`：只变目标字段、注释/顺序保留；故意把某项设成非法值，确认整体不落盘；保存耗时对比（应显著下降） | P0 完成；需要一份"保存前/后 yaml"对比脚本（人工 diff 即可） |
| P1-2 | **asr 公共骨架（一次一家）** | 新建 `asr/ws_client.py`；先只迁 `aliyun_realtime.py` | 抽出"event loop 线程 + 音频队列 + `start()` 15s 等待 + `stop()` 收尾 + `state` 位 + 回调分发"；`AliyunRealtimeASR` 继承后只留协议差异（鉴权/帧格式/事件映射） | 阿里云录音一轮：中间帧、final、快速连点、断网重试；对比迁移前后日志（`会话统计：发送音频 N 块` 应一致） | P0-2 完成（常量已归位） |
| P1-3 | **`SessionState` 收口停机标志** | `core/app.py` + `core/asr_pipeline.py` | 把 6 个布尔收进一个 `dataclass`，并给出**具名语义属性**（如 `should_flush_tail` / `should_discard`）；**第一阶段只做"新增属性 + 旧字段双写"**，读写方逐步切换 | 逐一跑 5 种停止语境：热键停、静音自动停、60s 硬超时、删除键打断、左键打断，检查"是否上屏/是否丢字/是否残留文字"符合现状 | P0-1 完成（护栏已在） |
| P1-4 | **设置窗口按"页"拆文件** | `ui/settings_dialog.py` → 新建 `ui/settings_workshop.py`、`ui/settings_steam.py`、`ui/settings_diag.py`（连通性测试）、`ui/settings_engine_order.py` | 每次只搬一块（建议顺序：创意工坊 → Steam 云 → 连通性测试 → 引擎排序），搬成 `mixin` 或独立 `QWidget`；**不动 `_FIELDS` 表与 `_save`** | 每搬一块：设置窗能开、对应页能渲染、该页按钮能用（工坊列表刷新/云同步/测试连接/拖拽排序）；搜索仍能命中该页字段 | P1-1 完成（保存路径已稳） |
| P1-5 | **combo 值改用 itemData** | `settings_dialog._make_widget` / `_save` / `_combo_value_keys` | 下拉项存原始值到 `itemData`，保存读 `currentData()`，删除"显示文本反查"分支 | 切中文/英文各保存一次，`config.yaml` 值一致；改一条 combo 词条文案后保存，值不变 | 可与 P1-4 并行 |

### P2：暂缓（需要前置安全网，收益是长期可维护性）

| # | 事项 | 为什么现在不做 | 建议前置 |
|---|---|---|---|
| P2-1 | 配置 schema 化（dataclass/TypedDict + 显式校验），替代 `getattr` 兜底 | 触及所有模块读配置的写法，回归面最大；且现有 `_FIELDS` 表已隐含一份 schema，可先让二者对齐再谈代码生成 | 为 `validate_config` 补纯逻辑测试 |
| P2-2 | `loader.py` 三分（`io` / `schema` / `policy`） | 纯搬迁但被全仓 import，风险中等；`build_qwen_ws_url` 应归 asr 层 | P1-1 完成；grep 出全部 import 点 |
| P2-3 | `VoiceApp` 真拆分（服务对象取代 `app` 入参） | 62 字段 + 4 模块共享，等价于重写编排层；无测试时风险不可控 | P1-3 完成，`SessionState` 稳定 |
| P2-4 | `stop_session` 停机语义重排 | 最脆弱、最值钱，也最需要"能回放场景"的验证手段；应放在有 pytest 覆盖之后 | 为 `stop_session` 的决策函数抽取纯函数 + 表驱动测试（见 P2-6） |
| P2-5 | 注入器拆分（Win32 封装 / 剪贴板 / 逐字策略 / 合成键抑制） | 与删除键打断互锁（A7），拆分期间容易出现时序回归 | 手工回归清单固定（见 §6） |
| P2-6 | 建最小测试网 | 需要环境支持（Windows 专属模块无法在 Linux 跑），但**纯逻辑部分可以先做** | 见下方"可先测清单" |

**可先测清单（不依赖 Qt / Windows，Linux 沙箱可跑）**：
`hotkey/hold.py`（按/放/轻点状态机）、`audio/vad.py`（能量与静音判定）、`core/voice_commands.py`（触发词与前缀探测）、`postprocess/openai_client.py`（响应解析）、`postprocess/prompt_presets.py`、`config/loader.py` 的行级补丁（用临时文件 + 断言回读）、`core/llm_replace.py` 的**决策函数**（把 5 道闸抽成纯函数后测）、`steam_integration.strip_secret_fields` / `merge_cloud_config`。
这些模块的共性：**入参明确、无 Qt、无 Win32**。它们覆盖了"最容易写错且最容易测"的部分。

### P3：不建议做（本轮明确划出边界）

- ❌ 重写设置窗口（4 839 行 → 新框架）：收益是"结构好看"，成本是全部交互回归，且字段表已可用。
- ❌ 引入官方 ASR SDK 替换手写协议：5 套协议是产品差异化资产（热词、二遍识别、语气词过滤、resource_id 合成都依赖裸协议），换 SDK 等于推翻能力面。
- ❌ 统一两套主题机制 / 替换 UI 框架：与本次目标无关。
- ❌ 在 P0/P1 未完成时动 `stop_session`、`_on_asr_result`、注入器时序。

---

## 6. 无自动化测试下的验证办法

1. **手工回归清单（每次改动必跑，按风险从高到低）**
   - 点按一次录音 → 中途按热键停 → 文字完整上屏
   - 说完自动静音停止 → 尾句不丢（FunASR / 腾讯 preview 两个引擎各一次）
   - 60s 硬超时停止 → 有提示、正常回待机
   - 录音中按 Backspace / 左键点悬浮条 → 文字丢弃、不残留
   - 长按模式：按住说、松手停；按住后快速松手（延后 toggle 窗口）；长按 + AI 修正
   - LLM 修正：普通、wait 模式、修正期间切窗口、修正期间说下一句
   - 语音命令：触发词待命、「帮我」AI 命令、「删除那句」
   - 语音对话：进/出对话、barge-in 打断、长按闸门、耳机提示
   - 设置：改一项保存 / 改多项保存 / 取消 / 重置默认 / 搜索直达
   - 热加载：手改 yaml 改热键、改引擎、改主题
   - 退出：托盘退出、提权重启（`--replace`）、`--hidden` 二次启动
2. **静态断言（可脚本化，适合每次提交跑）**
   - `python -m compileall asr_voice`（语法与部分导入问题）
   - 常量唯一性 grep（P0-2/P0-3/P0-4 的验收）
   - `from asr_voice.config.loader import *` 类冒烟（Linux 下可跑的纯逻辑导入）
3. **日志对账**：现有日志已覆盖关键节点（"开始语音会话"、"ASR 连接就绪（预缓冲 N 块）"、"阿里云会话统计：发送音频 N 块"、"LLM 修正已替换：N 字 -> M 字"、"收尾完成：耗时 X ms"）。改造前后同一操作序列的日志行应可逐条对齐——**这是当前最接近"回归测试"的手段**。

---

## 7. 建议的施工顺序（一句话版）

```
P0-1 音频回调护栏  →  P0-2 协议常量  →  P0-3 单实例常量  →  P0-4 UI 状态常量
        ↓                                                      ↓
P1-1 配置批量写  →  P1-5 combo itemData  →  P1-4 设置窗拆页  →  P1-3 SessionState  →  P1-2 asr 骨架
        ↓
P2-6 纯逻辑测试网  →  P2-4 stop_session 重排  →  P2-2 loader 三分  →  P2-3 VoiceApp 真拆分
```

理由：先消除"静默失效"（音频/单实例/常量），再收口"唯一的写盘口"（配置批量写），再拆"最大的单文件"（设置窗，纯搬运），最后才动"最脆弱的编排"（stop_session / VoiceApp）。
`asr` 骨架迁移放在 P1 末尾、逐个引擎推进，因为它需要最多的实机验证（4 家云端各一套密钥）。
