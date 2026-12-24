const manifest = {"name":"ORI Deck"};
const API_VERSION = 3;
const internalAPIConnection = window.__DECKY_SECRET_INTERNALS_DO_NOT_USE_OR_YOU_WILL_BE_FIRED_deckyLoaderAPIInit;
if (!internalAPIConnection) {
    throw new Error('[@decky/api]: Failed to connect to the loader as as the loader API was not initialized. This is likely a bug in Decky Loader.');
}
let api;
try {
    api = internalAPIConnection.connect(API_VERSION, manifest.name);
}
catch {
    api = internalAPIConnection.connect(1, manifest.name);
    console.warn(`[@decky/api] Requested API version ${API_VERSION} but the running loader only supports version 1. Some features may not work.`);
}
if (api._version != API_VERSION) {
    console.warn(`[@decky/api] Requested API version ${API_VERSION} but the running loader only supports version ${api._version}. Some features may not work.`);
}
const callable = api.callable;
const addEventListener = api.addEventListener;
const removeEventListener = api.removeEventListener;
const routerHook = api.routerHook;
const definePlugin = (fn) => {
    return (...args) => {
        return fn(...args);
    };
};

const getConfig = callable("get_config");
const saveConfig = callable("save_config");
const getStatus = callable("get_status");
const setupWorker = callable("setup_worker");
const refreshWebConfig = callable("refresh_web_config");
const startWebConfig = callable("start_web_config");
const stopWebConfig = callable("stop_web_config");
const ENGINE_LABELS = {
    aliyun: "阿里云百炼",
    tencent: "腾讯云",
    volcengine: "火山引擎",
    xfyun: "讯飞",
};
const TAB_IDS = ["status", "engine", "llm", "recording"];
const STATE_LABELS = {
    idle: "待机",
    connecting: "连接中",
    recording: "录音中",
    stopping: "收尾中",
    correcting: "LLM 修正中",
};
const HOTKEY_LABELS = {
    DECK_L4: "背键 L4（左上）",
    DECK_L5: "背键 L5（左下）",
    DECK_R4: "背键 R4（右上）",
    DECK_R5: "背键 R5（右下）",
    DECK_L1: "肩键 L1",
    DECK_R1: "肩键 R1",
    DECK_LPAD_CLICK: "左触摸板（按下）",
    DECK_RPAD_CLICK: "右触摸板（按下）",
    DECK_LPAD_TOUCH: "左触摸板（触摸）",
    DECK_RPAD_TOUCH: "右触摸板（触摸）",
};
// 选项名称对齐主分支主程序设置界面的实际候选：
// 腾讯云高级设置直接显示模型 ID；阿里/火山/讯飞使用分类/计费选项名
const TENCENT_MODELS = [
    { label: "16k_zh_en_2.0", data: "16k_zh_en_2.0" },
    { label: "16k_zh_en_speaker_2.0", data: "16k_zh_en_speaker_2.0" },
    { label: "Hy-ASR", data: "Hy-ASR" },
    { label: "16k_zh_en", data: "16k_zh_en" },
    { label: "16k_multi_lang", data: "16k_multi_lang" },
    { label: "16k_en_large", data: "16k_en_large" },
    { label: "16k_zh", data: "16k_zh" },
    { label: "16k_zh-TW", data: "16k_zh-TW" },
    { label: "16k_zh_edu", data: "16k_zh_edu" },
    { label: "16k_zh_medical", data: "16k_zh_medical" },
    { label: "16k_yue", data: "16k_yue" },
    { label: "16k_zh_dialect", data: "16k_zh_dialect" },
];
const ALIYUN_MODELS = [
    { label: "大模型版 · Qwen Audio", data: "qwen-audio-3.0-asr-flash-streaming" },
    { label: "通用引擎 · Paraformer v2", data: "paraformer-realtime-v2" },
];
const VOLCENGINE_FAMILIES = [
    { label: "豆包大模型 2.0", data: "seedasr" },
    { label: "豆包大模型 1.0", data: "bigasr" },
];
const VOLCENGINE_BILLINGS = [
    { label: "按时长计费", data: "duration" },
    { label: "按并发计费", data: "concurrent" },
];
const XFYUN_STD_LANGS = [
    { label: "中文 / 中英混合", data: "cn" },
    { label: "英文", data: "en" },
];
const parseVolcResource = (resourceId) => {
    const parts = String(resourceId || "").split(".");
    if (parts.length >= 4 && parts[0] === "volc" && parts[2] === "sauc") {
        return { family: parts[1], billing: parts[3] };
    }
    return { family: "seedasr", billing: "duration" };
};
const volcResourceId = (family, billing) => `volc.${family}.sauc.${billing}`;
const withCurrentOption = (options, current) => {
    if (!current || options.some((o) => o.data === current))
        return options;
    return [{ label: `${current}（当前配置）`, data: current }, ...options];
};
const hotkeyLabel = (spec) => String(spec || "")
    .split("+")
    .map((part) => part.trim())
    .filter(Boolean)
    .map((part) => HOTKEY_LABELS[part] || part)
    .join(" + ");
const splitHotkey = (spec) => {
    const parts = String(spec || "")
        .split("+")
        .map((part) => part.trim())
        .filter((part) => Boolean(part) && Boolean(HOTKEY_LABELS[part]));
    const primary = parts[0] || "DECK_L4";
    const combo = parts.find((part, index) => index > 0 && part !== primary) || "";
    return { primary, combo };
};
function Content() {
    const [cfg, setCfg] = SP_REACT.useState(null);
    const [meta, setMeta] = SP_REACT.useState(null);
    const [status, setStatus] = SP_REACT.useState(null);
    const [webInfo, setWebInfo] = SP_REACT.useState(null);
    const [confirmingWeb, setConfirmingWeb] = SP_REACT.useState(false);
    const [webBusy, setWebBusy] = SP_REACT.useState(false);
    const [saving, setSaving] = SP_REACT.useState(false);
    const [installing, setInstalling] = SP_REACT.useState(false);
    const [notice, setNotice] = SP_REACT.useState("");
    const [loadError, setLoadError] = SP_REACT.useState("");
    const [activeTab, setActiveTab] = SP_REACT.useState("status");
    const [focusedTab, setFocusedTab] = SP_REACT.useState(null);
    SP_REACT.useEffect(() => {
        let alive = true;
        (async () => {
            try {
                const [configResp, statusResp] = await Promise.all([
                    getConfig(),
                    getStatus(),
                ]);
                if (!alive)
                    return;
                setCfg(configResp.config);
                setMeta({
                    engines: configResp.engines,
                    hotkey_choices: configResp.hotkey_choices,
                    clipboard_backends: configResp.clipboard_backends,
                    default_llm_prompt: configResp.default_llm_prompt || "",
                });
                if (configResp.web)
                    setWebInfo(configResp.web);
                setStatus(statusResp);
            }
            catch (e) {
                if (alive)
                    setLoadError(`读取配置失败：${String(e)}`);
            }
        })();
        const listener = addEventListener("ori_deck_state", (payload) => {
            setStatus(payload);
        });
        return () => {
            alive = false;
            removeEventListener("ori_deck_state", listener);
        };
    }, []);
    SP_REACT.useEffect(() => {
        const switchTab = (dir) => {
            setActiveTab((cur) => {
                const idx = TAB_IDS.indexOf(cur);
                if (dir < 0)
                    return TAB_IDS[(idx <= 0 ? TAB_IDS.length : idx) - 1];
                return TAB_IDS[(idx + 1) % TAB_IDS.length];
            });
        };
        // 原始按键事件有明确的按下/抬起边沿，长按 L1/R1 不会连续翻页。
        let unregisterRaw = null;
        let heldLeft = false;
        let heldRight = false;
        try {
            const input = window.SteamClient?.Input;
            if (input && typeof input.RegisterForControllerInputMessages === "function") {
                const reg = input.RegisterForControllerInputMessages((_controllerIndex, button, pressed) => {
                    if (button === 30) {
                        if (pressed && !heldLeft) {
                            heldLeft = true;
                            switchTab(-1);
                        }
                        else if (!pressed) {
                            heldLeft = false;
                        }
                    }
                    else if (button === 31) {
                        if (pressed && !heldRight) {
                            heldRight = true;
                            switchTab(1);
                        }
                        else if (!pressed) {
                            heldRight = false;
                        }
                    }
                });
                if (reg && typeof reg.unregister === "function") {
                    unregisterRaw = () => reg.unregister();
                }
            }
        }
        catch (e) {
            console.warn("ORI Deck 原始肩键监听注册失败", e);
        }
        const nav = DFL.getFocusNavController();
        let restoreCatchAll = null;
        let lastFallbackAt = 0;
        if (nav && typeof nav.SetCatchAllGamepadInput === "function") {
            const previous = nav.m_fnCatchAllGamepadInput || null;
            const handler = (button) => {
                if (button !== DFL.GamepadButton.BUMPER_LEFT && button !== DFL.GamepadButton.BUMPER_RIGHT) {
                    return false;
                }
                if (!unregisterRaw) {
                    const now = Date.now();
                    if (now - lastFallbackAt > 500) {
                        lastFallbackAt = now;
                        switchTab(button === DFL.GamepadButton.BUMPER_LEFT ? -1 : 1);
                    }
                }
                return true;
            };
            try {
                nav.SetCatchAllGamepadInput(handler);
                restoreCatchAll = () => {
                    if (nav.m_fnCatchAllGamepadInput === handler) {
                        nav.SetCatchAllGamepadInput(previous);
                    }
                };
            }
            catch (e) {
                console.warn("ORI Deck 肩键拦截注册失败", e);
            }
        }
        return () => {
            if (unregisterRaw)
                unregisterRaw();
            if (restoreCatchAll) {
                try {
                    restoreCatchAll();
                }
                catch (e) {
                    console.warn("ORI Deck 肩键监听清理失败", e);
                }
            }
        };
    }, []);
    const setField = (section, key, value) => {
        setCfg((prev) => {
            if (!prev)
                return prev;
            const root = prev;
            const sec = root[section] || {};
            return { ...prev, [section]: { ...sec, [key]: value } };
        });
    };
    const persistConfig = async (nextCfg, okMessage) => {
        setSaving(true);
        setNotice("");
        try {
            const resp = await saveConfig(nextCfg);
            if (resp.ok) {
                if (resp.config)
                    setCfg(resp.config);
                setNotice(okMessage);
            }
            else {
                setNotice(resp.message || "保存失败");
            }
        }
        catch (e) {
            setNotice(`保存失败：${String(e)}`);
        }
        finally {
            setSaving(false);
        }
    };
    const onSave = async () => {
        if (!cfg || saving)
            return;
        await persistConfig(cfg, "已保存，下一次录音生效");
    };
    const onStartWeb = async () => {
        if (webBusy)
            return;
        setWebBusy(true);
        try {
            const info = await startWebConfig();
            setWebInfo(info);
            setConfirmingWeb(false);
            setNotice(info.message || (info.running ? "局域网配置服务已启动" : "启动失败"));
        }
        catch (e) {
            setNotice(`启动失败：${String(e)}`);
        }
        finally {
            setWebBusy(false);
        }
    };
    const onStopWeb = async () => {
        if (webBusy)
            return;
        setWebBusy(true);
        try {
            const info = await stopWebConfig();
            setWebInfo(info);
            setConfirmingWeb(false);
            setNotice(info.message || "局域网配置服务已停止");
        }
        catch (e) {
            setNotice(`停止失败：${String(e)}`);
        }
        finally {
            setWebBusy(false);
        }
    };
    const onRefreshWeb = async () => {
        try {
            const info = await refreshWebConfig();
            setWebInfo(info);
        }
        catch (e) {
            setNotice(`刷新访问地址失败：${String(e)}`);
        }
    };
    const onSetupWorker = async () => {
        if (installing)
            return;
        setInstalling(true);
        setNotice("正在创建 worker 运行环境并安装 numpy / websockets…");
        try {
            const resp = await setupWorker();
            setNotice(resp.message || (resp.ok ? "依赖已安装" : "安装失败"));
        }
        catch (e) {
            setNotice(`安装失败：${String(e)}`);
        }
        finally {
            setInstalling(false);
        }
    };
    if (loadError) {
        return (SP_JSX.jsx(DFL.PanelSection, { title: "ORI Deck", children: SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx("div", { style: { color: "#ff8a80", fontSize: 12 }, children: loadError }) }) }));
    }
    if (!cfg || !meta) {
        return (SP_JSX.jsx(DFL.PanelSection, { title: "ORI Deck", children: SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx("div", { style: { fontSize: 12 }, children: "\u6B63\u5728\u8BFB\u53D6\u914D\u7F6E\u2026" }) }) }));
    }
    const worker = status?.worker;
    const workerText = worker
        ? worker.running
            ? "运行中"
            : worker.installed
                ? "已安装（未运行）"
                : "未安装识别依赖"
        : "未知";
    const stateText = STATE_LABELS[status?.state || "idle"] || status?.state || "待机";
    const workerBusy = installing || Boolean(worker?.bootstrapping);
    const { primary: primaryHotkey, combo: comboHotkey } = splitHotkey(cfg.hotkey.key);
    const volcModel = parseVolcResource(cfg.volcengine.resource_id);
    const setHotkeyKey = (primary, combo) => {
        setField("hotkey", "key", combo && combo !== primary ? `${primary}+${combo}` : primary);
    };
    const tabs = [
        {
            id: "status",
            title: "状态",
            content: (SP_JSX.jsxs(SP_JSX.Fragment, { children: [SP_JSX.jsxs(DFL.PanelSection, { title: "\u8FD0\u884C\u72B6\u6001", children: [SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsxs("div", { style: { fontSize: 12, lineHeight: 1.6 }, children: [SP_JSX.jsxs("div", { children: ["\u70ED\u952E\uFF1A", hotkeyLabel(cfg.hotkey.key), "\uFF08", cfg.hotkey.mode === "toggle" ? "切换" : "按住说话", "\uFF09 \u00B7 \u72B6\u6001\uFF1A", stateText] }), SP_JSX.jsxs("div", { children: ["worker\uFF1A", workerText] }), status?.interim ? SP_JSX.jsxs("div", { children: ["\u8BC6\u522B\u4E2D\uFF1A", status.interim] }) : null, status?.last_result?.text ? (SP_JSX.jsxs("div", { children: ["\u6700\u8FD1\u7ED3\u679C", status.last_result.injected
                                                    ? "（已粘贴）"
                                                    : status.last_result.clipboard_ok
                                                        ? "（已复制，未粘贴）"
                                                        : "（未粘贴）", "\uFF1A", status.last_result.text] })) : null, status?.last_error ? (SP_JSX.jsxs("div", { style: { color: "#ff8a80" }, children: ["\u9519\u8BEF\uFF1A", status.last_error] })) : null, status?.hotkey_error ? (SP_JSX.jsx("div", { style: { color: "#ffb74d" }, children: status.hotkey_error })) : null, worker?.message && !worker.running ? (SP_JSX.jsx("div", { style: { opacity: 0.8 }, children: worker.message })) : null] }) }), worker && !worker.installed ? (SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.ButtonItem, { layout: "below", onClick: onSetupWorker, children: workerBusy ? "正在安装依赖…" : "安装识别依赖（numpy / websockets）" }) })) : null] }), SP_JSX.jsx(DFL.PanelSection, { title: "\u5C40\u57DF\u7F51\u914D\u7F6E\u670D\u52A1", children: webInfo?.running ? (SP_JSX.jsxs(SP_JSX.Fragment, { children: [SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsxs("div", { style: { fontSize: 12, lineHeight: 1.7, userSelect: "text" }, children: [SP_JSX.jsxs("div", { children: ["\u8BBF\u95EE\u5730\u5740\uFF1A", SP_JSX.jsx("span", { style: { fontFamily: "monospace", fontSize: 14, color: "#8ec5ff" }, children: webInfo.url })] }), SP_JSX.jsxs("div", { children: ["\u8BBF\u95EE\u7801\uFF086 \u4F4D\u6570\u5B57\uFF09\uFF1A", SP_JSX.jsx("span", { style: {
                                                            fontFamily: "monospace",
                                                            fontSize: 18,
                                                            fontWeight: 700,
                                                            letterSpacing: 2,
                                                        }, children: webInfo.token })] })] }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx("div", { style: { fontSize: 11, opacity: 0.75, lineHeight: 1.5 }, children: "\u5728\u540C\u4E00 Wi-Fi \u4E0B\uFF0C\u7528\u624B\u673A\u6216\u7535\u8111\u6D4F\u89C8\u5668\u8BBF\u95EE\u4E0A\u8FF0\u5730\u5740\u5E76\u8F93\u5165\u8BBF\u95EE\u7801\uFF0C\u5373\u53EF\u7BA1\u7406\u8BC6\u522B\u5F15\u64CE\u3001\u5BC6\u94A5\u53CA\u9AD8\u7EA7\u53C2\u6570\u3002 \u914D\u7F6E\u4FDD\u5B58\u540E\u4E8E\u4E0B\u4E00\u6B21\u5F55\u97F3\u751F\u6548\uFF1B\u5EFA\u8BAE\u4EC5\u5728\u53EF\u4FE1\u7F51\u7EDC\u4E2D\u4E34\u65F6\u4F7F\u7528\uFF0C\u5B8C\u6210\u540E\u53CA\u65F6\u505C\u6B62\u670D\u52A1\u3002" }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.ButtonItem, { layout: "below", onClick: onRefreshWeb, children: "\u5237\u65B0\u8BBF\u95EE\u5730\u5740" }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.ButtonItem, { layout: "below", onClick: onStopWeb, children: webBusy ? "正在停止…" : "停止服务" }) })] })) : confirmingWeb ? (SP_JSX.jsxs(SP_JSX.Fragment, { children: [SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx("div", { style: { fontSize: 12, lineHeight: 1.6, color: "#ffb74d" }, children: "\u5B89\u5168\u63D0\u793A\uFF1A\u542F\u52A8\u540E\u5C06\u5728\u5F53\u524D\u5C40\u57DF\u7F51\u5185\u4EE5 HTTP \u660E\u6587\u63D0\u4F9B\u914D\u7F6E\u9875\u9762\uFF0C\u53EF\u8BFB\u53D6\u548C\u4FEE\u6539\u4E91\u7AEF\u5F15\u64CE\u5BC6\u94A5\u3002 \u8BF7\u4EC5\u5728\u53EF\u4FE1\u7F51\u7EDC\u4E2D\u4E34\u65F6\u4F7F\u7528\uFF0C\u5B8C\u6210\u540E\u53CA\u65F6\u505C\u6B62\u670D\u52A1\u3002" }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.ButtonItem, { layout: "below", onClick: onStartWeb, children: webBusy ? "正在启动…" : "确认启动" }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.ButtonItem, { layout: "below", onClick: () => setConfirmingWeb(false), children: "\u53D6\u6D88" }) })] })) : (SP_JSX.jsxs(SP_JSX.Fragment, { children: [SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx("div", { style: { fontSize: 12, lineHeight: 1.6 }, children: "\u914D\u7F6E\u670D\u52A1\u9ED8\u8BA4\u5173\u95ED\u3002\u5982\u9700\u4ECE\u624B\u673A\u6216\u7535\u8111\u7F16\u8F91\u5BC6\u94A5\u4E0E\u53C2\u6570\uFF0C\u8BF7\u624B\u52A8\u542F\u52A8\u3002" }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.ButtonItem, { layout: "below", onClick: () => setConfirmingWeb(true), children: "\u542F\u52A8\u5C40\u57DF\u7F51\u914D\u7F6E\u670D\u52A1\u2026" }) })] })) })] })),
        },
        {
            id: "engine",
            title: "引擎",
            content: (SP_JSX.jsxs(DFL.PanelSection, { title: "\u4E91\u7AEF\u8BC6\u522B\u5F15\u64CE", children: [SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.DropdownItem, { label: "\u5F53\u524D\u5F15\u64CE", rgOptions: meta.engines.map((e) => ({
                                label: ENGINE_LABELS[e] || e,
                                data: e,
                            })), selectedOption: cfg.engine, onChange: (option) => {
                                if (!cfg)
                                    return;
                                const nextEngine = String(option.data || "");
                                if (!nextEngine || nextEngine === cfg.engine)
                                    return;
                                const nextCfg = { ...cfg, engine: nextEngine };
                                setCfg(nextCfg);
                                void persistConfig(nextCfg, `已切换引擎：${ENGINE_LABELS[nextEngine] || nextEngine}（已保存）`);
                            } }) }), cfg.engine === "aliyun" ? (SP_JSX.jsxs(SP_JSX.Fragment, { children: [SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "\u767E\u70BC API Key", bIsPassword: true, value: cfg.aliyun.api_key, onChange: (e) => setField("aliyun", "api_key", e.target.value) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.DropdownItem, { label: "\u6A21\u578B", rgOptions: withCurrentOption(ALIYUN_MODELS, cfg.aliyun.model), selectedOption: cfg.aliyun.model, onChange: (option) => setField("aliyun", "model", option.data) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.ToggleField, { label: "\u8FC7\u6EE4\u8BED\u6C14\u8BCD", checked: cfg.aliyun.disfluency_removal, onChange: (v) => setField("aliyun", "disfluency_removal", v) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "\u65AD\u53E5\u9759\u97F3\u9608\u503C (ms)", value: String(cfg.aliyun.max_sentence_silence), onChange: (e) => setField("aliyun", "max_sentence_silence", Number(e.target.value) || 800) }) })] })) : null, cfg.engine === "tencent" ? (SP_JSX.jsxs(SP_JSX.Fragment, { children: [SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "AppID", value: cfg.tencent.app_id, onChange: (e) => setField("tencent", "app_id", e.target.value) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "SecretId", value: cfg.tencent.secret_id, onChange: (e) => setField("tencent", "secret_id", e.target.value) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "SecretKey", bIsPassword: true, value: cfg.tencent.secret_key, onChange: (e) => setField("tencent", "secret_key", e.target.value) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.DropdownItem, { label: "\u6A21\u578B", rgOptions: withCurrentOption(TENCENT_MODELS, cfg.tencent.engine_model_type), selectedOption: cfg.tencent.engine_model_type, onChange: (option) => setField("tencent", "engine_model_type", option.data) }) })] })) : null, cfg.engine === "volcengine" ? (SP_JSX.jsxs(SP_JSX.Fragment, { children: [SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "API Key\uFF08\u65B0\u7248\u5355\u5BC6\u94A5\uFF09", bIsPassword: true, value: cfg.volcengine.api_key, onChange: (e) => setField("volcengine", "api_key", e.target.value) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "App ID\uFF08\u65E7\u7248\u53CC\u5BC6\u94A5\uFF09", value: cfg.volcengine.app_id, onChange: (e) => setField("volcengine", "app_id", e.target.value) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "Access Token\uFF08\u65E7\u7248\u53CC\u5BC6\u94A5\uFF09", bIsPassword: true, value: cfg.volcengine.access_token, onChange: (e) => setField("volcengine", "access_token", e.target.value) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.DropdownItem, { label: "\u6A21\u578B", rgOptions: withCurrentOption(VOLCENGINE_FAMILIES, volcModel.family), selectedOption: volcModel.family, onChange: (option) => setField("volcengine", "resource_id", volcResourceId(option.data, volcModel.billing)) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.DropdownItem, { label: "\u8BA1\u8D39\u65B9\u5F0F", rgOptions: withCurrentOption(VOLCENGINE_BILLINGS, volcModel.billing), selectedOption: volcModel.billing, onChange: (option) => setField("volcengine", "resource_id", volcResourceId(volcModel.family, option.data)) }) })] })) : null, cfg.engine === "xfyun" ? (SP_JSX.jsxs(SP_JSX.Fragment, { children: [SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.DropdownItem, { label: "\u8BAF\u98DE\u7248\u672C", rgOptions: [
                                        { label: "实时语音转写大模型", data: "llm" },
                                        { label: "实时语音转写标准版", data: "std" },
                                    ], selectedOption: cfg.xfyun.edition, onChange: (option) => setField("xfyun", "edition", option.data) }) }), cfg.xfyun.edition === "std" ? (SP_JSX.jsxs(SP_JSX.Fragment, { children: [SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "\u6807\u51C6\u7248 AppID", value: cfg.xfyun.std_app_id, onChange: (e) => setField("xfyun", "std_app_id", e.target.value) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "\u6807\u51C6\u7248 APIKey", bIsPassword: true, value: cfg.xfyun.std_api_key, onChange: (e) => setField("xfyun", "std_api_key", e.target.value) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.DropdownItem, { label: "\u8BED\u79CD", rgOptions: withCurrentOption(XFYUN_STD_LANGS, cfg.xfyun.std_lang), selectedOption: cfg.xfyun.std_lang, onChange: (option) => setField("xfyun", "std_lang", option.data) }) })] })) : (SP_JSX.jsxs(SP_JSX.Fragment, { children: [SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "AppID", value: cfg.xfyun.app_id, onChange: (e) => setField("xfyun", "app_id", e.target.value) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "APIKey", bIsPassword: true, value: cfg.xfyun.api_key, onChange: (e) => setField("xfyun", "api_key", e.target.value) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "APISecret", bIsPassword: true, value: cfg.xfyun.api_secret, onChange: (e) => setField("xfyun", "api_secret", e.target.value) }) })] }))] })) : null] })),
        },
        {
            id: "llm",
            title: "LLM",
            content: (SP_JSX.jsxs(DFL.PanelSection, { title: "LLM \u6587\u672C\u4FEE\u6B63", children: [SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.ToggleField, { label: "\u542F\u7528 LLM \u4FEE\u6B63\uFF08\u7C98\u8D34\u524D\u5904\u7406\uFF09", checked: cfg.llm.enable, onChange: (v) => setField("llm", "enable", v) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "\u63A5\u53E3\u5730\u5740 base_url", value: cfg.llm.base_url, onChange: (e) => setField("llm", "base_url", e.target.value) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "API Key", bIsPassword: true, value: cfg.llm.api_key, onChange: (e) => setField("llm", "api_key", e.target.value) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "\u6A21\u578B", value: cfg.llm.model, onChange: (e) => setField("llm", "model", e.target.value) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "\u8D85\u65F6 (ms)", value: String(cfg.llm.timeout_ms), onChange: (e) => setField("llm", "timeout_ms", Number(e.target.value) || 3000) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "\u4FEE\u6B63\u63D0\u793A\u8BCD\uFF08\u9700\u542B {text} \u5360\u4F4D\uFF09", value: cfg.llm.prompt, onChange: (e) => setField("llm", "prompt", e.target.value) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.ButtonItem, { layout: "below", onClick: () => setField("llm", "prompt", meta.default_llm_prompt), children: "\u6062\u590D\u4E3B\u7A0B\u5E8F\u5185\u7F6E\u63D0\u793A\u8BCD" }) })] })),
        },
        {
            id: "recording",
            title: "热键",
            content: (SP_JSX.jsxs(DFL.PanelSection, { title: "\u70ED\u952E\u4E0E\u5F55\u97F3", children: [SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.DropdownItem, { label: "\u89E6\u53D1\u952E\uFF08Deck \u624B\u67C4\uFF09", rgOptions: meta.hotkey_choices.map((k) => ({ label: hotkeyLabel(k), data: k })), selectedOption: primaryHotkey, onChange: (option) => {
                                const nextPrimary = option.data;
                                setHotkeyKey(nextPrimary, comboHotkey === nextPrimary ? "" : comboHotkey);
                            } }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.DropdownItem, { label: "\u7EC4\u5408\u952E\uFF08\u53EF\u9009\uFF0C\u9700\u540C\u65F6\u6309\u4F4F\uFF09", rgOptions: [
                                { label: "无（单键触发）", data: "" },
                                ...meta.hotkey_choices
                                    .filter((k) => k !== primaryHotkey)
                                    .map((k) => ({ label: hotkeyLabel(k), data: k })),
                            ], selectedOption: comboHotkey, onChange: (option) => setHotkeyKey(primaryHotkey, option.data) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.DropdownItem, { label: "\u89E6\u53D1\u65B9\u5F0F", rgOptions: [
                                { label: "按住说话，松手结束", data: "hold" },
                                { label: "按一下开始，再按一下结束", data: "toggle" },
                            ], selectedOption: cfg.hotkey.mode, onChange: (option) => setField("hotkey", "mode", option.data) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "\u9759\u97F3\u81EA\u52A8\u7ED3\u675F (\u79D2)", value: String(cfg.recording.auto_stop_seconds), onChange: (e) => setField("recording", "auto_stop_seconds", Number(e.target.value) || 0) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "\u6700\u957F\u5F55\u97F3 (\u79D2)", value: String(cfg.recording.max_session_seconds), onChange: (e) => setField("recording", "max_session_seconds", Number(e.target.value) || 60) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.DropdownItem, { label: "\u526A\u8D34\u677F\u5199\u5165\u65B9\u5F0F", rgOptions: meta.clipboard_backends.map((b) => ({ label: b, data: b })), selectedOption: cfg.clipboard.backend, onChange: (option) => setField("clipboard", "backend", option.data) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.ToggleField, { label: "\u63D0\u793A\u97F3\uFF08\u5F00\u59CB/\u5B8C\u6210/\u51FA\u9519\uFF09", checked: cfg.feedback.sound, onChange: (v) => setField("feedback", "sound", v) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.ToggleField, { label: "\u72B6\u6001\u901A\u77E5\uFF08\u5F55\u97F3\u4E2D/\u8BC6\u522B\u7ED3\u679C\uFF0C\u6E38\u620F\u6A21\u5F0F\u4E5F\u4F1A\u663E\u793A\uFF09", checked: cfg.feedback.notify, onChange: (v) => setField("feedback", "notify", v) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx("div", { style: { fontSize: 11, opacity: 0.75, lineHeight: 1.5 }, children: "\u526A\u8D34\u677F\u9ED8\u8BA4 auto\uFF1A\u684C\u9762\u6A21\u5F0F\u8D70 Klipper\uFF0C\u6E38\u620F\u6A21\u5F0F\u81EA\u52A8\u4F7F\u7528\u7CFB\u7EDF Python\uFF08Tkinter/GTK\uFF09 \u5199\u5165 X11 \u526A\u8D34\u677F\uFF08\u65E0\u9700\u5B89\u88C5 wl-copy/xclip\uFF09\u3002\u89E6\u53D1\u952E\u76F4\u63A5\u76D1\u542C Steam Deck \u5185\u7F6E\u624B\u67C4\u7684 \u80CC\u952E / \u80A9\u952E / \u89E6\u6478\u677F\u539F\u59CB\u8F93\u5165\uFF0C\u65E0\u9700\u5728 Steam \u63A7\u5236\u5668\u5E03\u5C40\u91CC\u6620\u5C04\u4E3A\u952E\u76D8\u952E\uFF1B \u53EF\u518D\u9009\u4E00\u4E2A\u7EC4\u5408\u952E\uFF0C\u9700\u540C\u65F6\u6309\u4F4F\u4E24\u4E2A\u952E\u624D\u89E6\u53D1\uFF1B\u6309\u952E\u4E8B\u4EF6\u4ECD\u4F1A\u540C\u65F6\u4F20\u7ED9\u5F53\u524D\u5E94\u7528\u6216\u6E38\u620F\u3002 \u6E38\u620F\u6A21\u5F0F\u5F55\u97F3\u65F6\u5C4F\u5E55\u9876\u90E8\u4F1A\u663E\u793A\u300C\u6B63\u5728\u5F55\u97F3\u300D\u6D6E\u5C42\uFF0C\u7ED3\u675F\u540E\u663E\u793A\u8BC6\u522B\u7ED3\u679C\uFF1B\u684C\u9762\u6A21\u5F0F\u7126\u70B9\u5728 \u684C\u9762\u80CC\u666F\u65F6\u53EA\u590D\u5236\u4E0D\u81EA\u52A8\u7C98\u8D34\uFF0C\u8D44\u6E90\u7BA1\u7406\u5668\u5730\u5740\u680F\u548C\u6587\u672C\u8F93\u5165\u6846\u4ECD\u4F1A\u81EA\u52A8\u7C98\u8D34\u3002" }) })] })),
        },
    ];
    const activeTabContent = tabs.find((tab) => tab.id === activeTab)?.content ?? tabs[0].content;
    return (SP_JSX.jsxs(SP_JSX.Fragment, { children: [SP_JSX.jsx(DFL.PanelSection, { children: SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsxs("div", { style: { display: "flex", alignItems: "center", gap: 6, width: "100%" }, children: [SP_JSX.jsx("span", { style: {
                                    flex: "0 0 auto",
                                    fontSize: 10,
                                    fontWeight: 700,
                                    lineHeight: 1,
                                    padding: "5px 5px",
                                    borderRadius: 5,
                                    background: "rgba(255, 255, 255, 0.16)",
                                    color: "rgba(255, 255, 255, 0.85)",
                                }, children: "L1" }), SP_JSX.jsx(DFL.Focusable, { "flow-children": "row", style: { display: "flex", gap: 6, flex: 1, minWidth: 0 }, children: tabs.map((tab) => {
                                    const active = tab.id === activeTab;
                                    const focused = tab.id === focusedTab;
                                    return (SP_JSX.jsx(DFL.Focusable, { preferredFocus: active, focusClassName: "ori-deck-tab-focus", onFocus: () => setFocusedTab(tab.id), onBlur: () => setFocusedTab((cur) => (cur === tab.id ? null : cur)), onGamepadFocus: () => setFocusedTab(tab.id), onGamepadBlur: () => setFocusedTab((cur) => (cur === tab.id ? null : cur)), onClick: () => setActiveTab(tab.id), onActivate: () => setActiveTab(tab.id), style: {
                                            flex: 1,
                                            minWidth: 0,
                                            padding: "8px 0",
                                            borderRadius: 8,
                                            textAlign: "center",
                                            fontSize: 13,
                                            fontWeight: 600,
                                            cursor: "pointer",
                                            outline: focused ? "2px solid #8ec5ff" : "2px solid transparent",
                                            outlineOffset: 2,
                                            boxShadow: focused ? "0 0 0 2px rgba(142, 197, 255, 0.35)" : "none",
                                            background: active
                                                ? "rgba(255, 255, 255, 0.92)"
                                                : focused
                                                    ? "rgba(255, 255, 255, 0.28)"
                                                    : "rgba(255, 255, 255, 0.14)",
                                            color: active ? "#1b2838" : "#ffffff",
                                        }, children: tab.title }, tab.id));
                                }) }), SP_JSX.jsx("span", { style: {
                                    flex: "0 0 auto",
                                    fontSize: 10,
                                    fontWeight: 700,
                                    lineHeight: 1,
                                    padding: "5px 5px",
                                    borderRadius: 5,
                                    background: "rgba(255, 255, 255, 0.16)",
                                    color: "rgba(255, 255, 255, 0.85)",
                                }, children: "R1" })] }) }) }), activeTabContent, SP_JSX.jsxs(DFL.PanelSection, { children: [SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.ButtonItem, { layout: "below", onClick: onSave, children: saving ? "正在保存…" : "保存配置" }) }), notice ? (SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx("div", { style: { fontSize: 11, opacity: 0.85 }, children: notice }) })) : null] })] }));
}
const OVERLAY_ACTIVE_STATES = ["connecting", "recording", "stopping", "correcting"];
const overlayBoxStyle = {
    background: "rgba(18, 20, 26, 0.92)",
    border: "1px solid rgba(255, 255, 255, 0.22)",
    borderRadius: 14,
    padding: "12px 18px",
    color: "#fff",
    fontSize: 16,
    fontWeight: 600,
    lineHeight: 1.4,
    textAlign: "center",
    boxShadow: "0 8px 24px rgba(0, 0, 0, 0.45)",
};
function GlobalStatusOverlay() {
    const [status, setStatus] = SP_REACT.useState(null);
    const [banner, setBanner] = SP_REACT.useState(null);
    const prevStateRef = SP_REACT.useRef("");
    const seenResultAtRef = SP_REACT.useRef(null);
    SP_REACT.useEffect(() => {
        let alive = true;
        const listener = addEventListener("ori_deck_state", (payload) => {
            if (!alive)
                return;
            const prev = prevStateRef.current;
            prevStateRef.current = payload.state;
            setStatus(payload);
            const at = payload.last_result?.at ?? null;
            if (payload.state === "idle") {
                if (prev && prev !== "idle") {
                    if (payload.last_error) {
                        setBanner({ kind: "err", text: payload.last_error });
                    }
                    else if (at !== null && at !== seenResultAtRef.current) {
                        setBanner(payload.last_result?.text
                            ? { kind: "ok", text: payload.last_result.text }
                            : { kind: "err", text: "未识别到内容" });
                    }
                }
                if (at !== null)
                    seenResultAtRef.current = at;
            }
        });
        return () => {
            alive = false;
            removeEventListener("ori_deck_state", listener);
        };
    }, []);
    SP_REACT.useEffect(() => {
        if (!banner)
            return;
        const timer = setTimeout(() => setBanner(null), 6000);
        return () => clearTimeout(timer);
    }, [banner]);
    const state = status?.state || "idle";
    const active = OVERLAY_ACTIVE_STATES.includes(state);
    if (!active && !banner)
        return null;
    let title = "";
    let detail = "";
    if (state === "connecting") {
        title = "正在连接识别服务…";
    }
    else if (state === "recording") {
        title = "正在录音";
        detail =
            status?.interim ||
                (status?.mode === "toggle" ? "再按一次触发键结束" : "松开触发键结束");
    }
    else if (state === "stopping") {
        title = "正在识别…";
    }
    else if (state === "correcting") {
        title = "正在修正文本…";
    }
    return (SP_JSX.jsxs("div", { style: {
            position: "fixed",
            top: 28,
            left: "50%",
            transform: "translateX(-50%)",
            zIndex: 2147483000,
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            gap: 8,
            pointerEvents: "none",
            maxWidth: "72vw",
        }, children: [active ? (SP_JSX.jsxs("div", { style: overlayBoxStyle, children: [SP_JSX.jsxs("div", { children: [state === "recording" ? (SP_JSX.jsx("span", { style: {
                                    display: "inline-block",
                                    width: 9,
                                    height: 9,
                                    borderRadius: "50%",
                                    background: "#ff5252",
                                    marginRight: 8,
                                    verticalAlign: "middle",
                                } })) : null, title] }), detail ? (SP_JSX.jsx("div", { style: { marginTop: 4, fontSize: 13, fontWeight: 400, opacity: 0.9 }, children: detail })) : null] })) : null, banner ? (SP_JSX.jsxs("div", { style: {
                    ...overlayBoxStyle,
                    borderColor: banner.kind === "ok" ? "rgba(129, 199, 132, 0.85)" : "rgba(239, 83, 80, 0.85)",
                    maxWidth: "72vw",
                }, children: [SP_JSX.jsx("div", { style: { fontSize: 12, fontWeight: 500, opacity: 0.8, marginBottom: 2 }, children: banner.kind === "ok" ? "识别完成" : "识别出错" }), SP_JSX.jsx("div", { style: { fontSize: 15, fontWeight: 500, whiteSpace: "pre-wrap", wordBreak: "break-word" }, children: banner.text })] })) : null] }));
}
var index = definePlugin(() => {
    try {
        routerHook.addGlobalComponent("OriDeckStatusOverlay", GlobalStatusOverlay);
    }
    catch (e) {
        console.warn("ORI Deck 全局浮层注册失败", e);
    }
    return {
        name: "ORI Deck",
        titleView: SP_JSX.jsx(SP_JSX.Fragment, { children: "ORI Deck" }),
        content: SP_JSX.jsx(Content, {}),
        icon: (SP_JSX.jsxs("svg", { width: "18", height: "18", viewBox: "0 0 24 24", fill: "none", "aria-hidden": "true", children: [SP_JSX.jsx("rect", { x: "9", y: "3", width: "6", height: "11", rx: "3", stroke: "currentColor", strokeWidth: "2" }), SP_JSX.jsx("path", { d: "M5 11a7 7 0 0 0 14 0M12 18v3M8 21h8", stroke: "currentColor", strokeWidth: "2", strokeLinecap: "round" })] })),
        onDismount() {
            try {
                routerHook.removeGlobalComponent("OriDeckStatusOverlay");
            }
            catch (e) {
                console.warn("ORI Deck 全局浮层移除失败", e);
            }
        },
    };
});

export { index as default };
//# sourceMappingURL=index.js.map
