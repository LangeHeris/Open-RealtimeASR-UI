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
const definePlugin = (fn) => {
    return (...args) => {
        return fn(...args);
    };
};

const getConfig = callable("get_config");
const saveConfig = callable("save_config");
const getStatus = callable("get_status");
const setupWorker = callable("setup_worker");
const ENGINE_LABELS = {
    aliyun: "阿里云百炼 Paraformer / Qwen-Audio",
    tencent: "腾讯云实时语音识别",
    volcengine: "火山引擎豆包流式识别",
    xfyun: "讯飞实时语音转写",
};
const STATE_LABELS = {
    idle: "待机",
    connecting: "连接中",
    recording: "录音中",
    stopping: "收尾中",
    correcting: "LLM 修正中",
};
function Content() {
    const [cfg, setCfg] = SP_REACT.useState(null);
    const [meta, setMeta] = SP_REACT.useState(null);
    const [status, setStatus] = SP_REACT.useState(null);
    const [saving, setSaving] = SP_REACT.useState(false);
    const [installing, setInstalling] = SP_REACT.useState(false);
    const [notice, setNotice] = SP_REACT.useState("");
    const [loadError, setLoadError] = SP_REACT.useState("");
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
                });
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
    const setField = (section, key, value) => {
        setCfg((prev) => {
            if (!prev)
                return prev;
            const root = prev;
            const sec = root[section] || {};
            return { ...prev, [section]: { ...sec, [key]: value } };
        });
    };
    const onSave = async () => {
        if (!cfg || saving)
            return;
        setSaving(true);
        setNotice("");
        try {
            const resp = await saveConfig(cfg);
            if (resp.ok) {
                if (resp.config)
                    setCfg(resp.config);
                setNotice("已保存，下一次录音生效");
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
    return (SP_JSX.jsxs(SP_JSX.Fragment, { children: [SP_JSX.jsxs(DFL.PanelSection, { title: "\u72B6\u6001", children: [SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsxs("div", { style: { fontSize: 12, lineHeight: 1.6 }, children: [SP_JSX.jsxs("div", { children: ["\u70ED\u952E\uFF1A", cfg.hotkey.key, "\uFF08", cfg.hotkey.mode === "toggle" ? "切换" : "按住说话", "\uFF09 \u00B7 \u72B6\u6001\uFF1A", stateText] }), SP_JSX.jsxs("div", { children: ["worker\uFF1A", workerText] }), status?.interim ? SP_JSX.jsxs("div", { children: ["\u8BC6\u522B\u4E2D\uFF1A", status.interim] }) : null, status?.last_result?.text ? (SP_JSX.jsxs("div", { children: ["\u6700\u8FD1\u7ED3\u679C", status.last_result.injected ? "（已粘贴）" : "（未粘贴）", "\uFF1A", status.last_result.text] })) : null, status?.last_error ? (SP_JSX.jsxs("div", { style: { color: "#ff8a80" }, children: ["\u9519\u8BEF\uFF1A", status.last_error] })) : null, status?.hotkey_error ? (SP_JSX.jsx("div", { style: { color: "#ffb74d" }, children: status.hotkey_error })) : null, worker?.message && !worker.running ? (SP_JSX.jsx("div", { style: { opacity: 0.8 }, children: worker.message })) : null] }) }), worker && !worker.installed ? (SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.ButtonItem, { layout: "below", onClick: onSetupWorker, children: workerBusy ? "正在安装依赖…" : "安装识别依赖（numpy / websockets）" }) })) : null, SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.ButtonItem, { layout: "below", onClick: onSave, children: saving ? "正在保存…" : "保存配置" }) }), notice ? (SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx("div", { style: { fontSize: 11, opacity: 0.85 }, children: notice }) })) : null] }), SP_JSX.jsxs(DFL.PanelSection, { title: "\u4E91\u7AEF\u8BC6\u522B\u5F15\u64CE", children: [SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.DropdownItem, { label: "\u5F53\u524D\u5F15\u64CE", rgOptions: meta.engines.map((e) => ({
                                label: ENGINE_LABELS[e] || e,
                                data: e,
                            })), selectedOption: cfg.engine, onChange: (option) => {
                                setCfg((prev) => (prev ? { ...prev, engine: option.data } : prev));
                            } }) }), cfg.engine === "aliyun" ? (SP_JSX.jsxs(SP_JSX.Fragment, { children: [SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "\u767E\u70BC API Key", bIsPassword: true, value: cfg.aliyun.api_key, onChange: (e) => setField("aliyun", "api_key", e.target.value) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "\u6A21\u578B", value: cfg.aliyun.model, onChange: (e) => setField("aliyun", "model", e.target.value) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.ToggleField, { label: "\u8FC7\u6EE4\u8BED\u6C14\u8BCD", checked: cfg.aliyun.disfluency_removal, onChange: (v) => setField("aliyun", "disfluency_removal", v) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "\u65AD\u53E5\u9759\u97F3\u9608\u503C (ms)", value: String(cfg.aliyun.max_sentence_silence), onChange: (e) => setField("aliyun", "max_sentence_silence", Number(e.target.value) || 800) }) })] })) : null, cfg.engine === "tencent" ? (SP_JSX.jsxs(SP_JSX.Fragment, { children: [SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "AppID", value: cfg.tencent.app_id, onChange: (e) => setField("tencent", "app_id", e.target.value) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "SecretId", value: cfg.tencent.secret_id, onChange: (e) => setField("tencent", "secret_id", e.target.value) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "SecretKey", bIsPassword: true, value: cfg.tencent.secret_key, onChange: (e) => setField("tencent", "secret_key", e.target.value) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "\u5F15\u64CE\u6A21\u578B\uFF08\u5982 Hy-ASR / 16k_zh_en_2.0\uFF09", value: cfg.tencent.engine_model_type, onChange: (e) => setField("tencent", "engine_model_type", e.target.value) }) })] })) : null, cfg.engine === "volcengine" ? (SP_JSX.jsxs(SP_JSX.Fragment, { children: [SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "API Key\uFF08\u65B0\u7248\u5355\u5BC6\u94A5\uFF09", bIsPassword: true, value: cfg.volcengine.api_key, onChange: (e) => setField("volcengine", "api_key", e.target.value) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "App ID\uFF08\u65E7\u7248\u53CC\u5BC6\u94A5\uFF09", value: cfg.volcengine.app_id, onChange: (e) => setField("volcengine", "app_id", e.target.value) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "Access Token\uFF08\u65E7\u7248\u53CC\u5BC6\u94A5\uFF09", bIsPassword: true, value: cfg.volcengine.access_token, onChange: (e) => setField("volcengine", "access_token", e.target.value) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "Resource ID", value: cfg.volcengine.resource_id, onChange: (e) => setField("volcengine", "resource_id", e.target.value) }) })] })) : null, cfg.engine === "xfyun" ? (SP_JSX.jsxs(SP_JSX.Fragment, { children: [SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.DropdownItem, { label: "\u8BAF\u98DE\u7248\u672C", rgOptions: [
                                        { label: "大模型版（rtasr_llm）", data: "llm" },
                                        { label: "标准版（rtasr）", data: "std" },
                                    ], selectedOption: cfg.xfyun.edition, onChange: (option) => setField("xfyun", "edition", option.data) }) }), cfg.xfyun.edition === "std" ? (SP_JSX.jsxs(SP_JSX.Fragment, { children: [SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "\u6807\u51C6\u7248 AppID", value: cfg.xfyun.std_app_id, onChange: (e) => setField("xfyun", "std_app_id", e.target.value) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "\u6807\u51C6\u7248 APIKey", bIsPassword: true, value: cfg.xfyun.std_api_key, onChange: (e) => setField("xfyun", "std_api_key", e.target.value) }) })] })) : (SP_JSX.jsxs(SP_JSX.Fragment, { children: [SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "AppID", value: cfg.xfyun.app_id, onChange: (e) => setField("xfyun", "app_id", e.target.value) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "APIKey", bIsPassword: true, value: cfg.xfyun.api_key, onChange: (e) => setField("xfyun", "api_key", e.target.value) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "APISecret", bIsPassword: true, value: cfg.xfyun.api_secret, onChange: (e) => setField("xfyun", "api_secret", e.target.value) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "\u8BED\u79CD\uFF08autodialect / autominor\uFF09", value: cfg.xfyun.lang, onChange: (e) => setField("xfyun", "lang", e.target.value) }) })] }))] })) : null] }), SP_JSX.jsxs(DFL.PanelSection, { title: "LLM \u6587\u672C\u4FEE\u6B63", children: [SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.ToggleField, { label: "\u542F\u7528 LLM \u4FEE\u6B63\uFF08\u7C98\u8D34\u524D\u5904\u7406\uFF09", checked: cfg.llm.enable, onChange: (v) => setField("llm", "enable", v) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "\u63A5\u53E3\u5730\u5740 base_url", value: cfg.llm.base_url, onChange: (e) => setField("llm", "base_url", e.target.value) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "API Key", bIsPassword: true, value: cfg.llm.api_key, onChange: (e) => setField("llm", "api_key", e.target.value) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "\u6A21\u578B", value: cfg.llm.model, onChange: (e) => setField("llm", "model", e.target.value) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "\u8D85\u65F6 (ms)", value: String(cfg.llm.timeout_ms), onChange: (e) => setField("llm", "timeout_ms", Number(e.target.value) || 3000) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "\u4FEE\u6B63\u63D0\u793A\u8BCD\uFF08\u7559\u7A7A\u4F7F\u7528\u5185\u7F6E\uFF1B\u7528 {text} \u5360\u4F4D\uFF09", value: cfg.llm.prompt, onChange: (e) => setField("llm", "prompt", e.target.value) }) })] }), SP_JSX.jsxs(DFL.PanelSection, { title: "\u70ED\u952E\u4E0E\u5F55\u97F3", children: [SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.DropdownItem, { label: "\u89E6\u53D1\u952E", rgOptions: meta.hotkey_choices.map((k) => ({ label: k, data: k })), selectedOption: cfg.hotkey.key, onChange: (option) => setField("hotkey", "key", option.data) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.DropdownItem, { label: "\u89E6\u53D1\u65B9\u5F0F", rgOptions: [
                                { label: "按住说话，松手结束", data: "hold" },
                                { label: "按一下开始，再按一下结束", data: "toggle" },
                            ], selectedOption: cfg.hotkey.mode, onChange: (option) => setField("hotkey", "mode", option.data) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "\u9759\u97F3\u81EA\u52A8\u7ED3\u675F (\u79D2)", value: String(cfg.recording.auto_stop_seconds), onChange: (e) => setField("recording", "auto_stop_seconds", Number(e.target.value) || 0) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.TextField, { label: "\u6700\u957F\u5F55\u97F3 (\u79D2)", value: String(cfg.recording.max_session_seconds), onChange: (e) => setField("recording", "max_session_seconds", Number(e.target.value) || 60) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.DropdownItem, { label: "\u526A\u8D34\u677F\u5199\u5165\u65B9\u5F0F", rgOptions: meta.clipboard_backends.map((b) => ({ label: b, data: b })), selectedOption: cfg.clipboard.backend, onChange: (option) => setField("clipboard", "backend", option.data) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.ToggleField, { label: "\u63D0\u793A\u97F3\uFF08\u5F00\u59CB/\u5B8C\u6210/\u51FA\u9519\uFF09", checked: cfg.feedback.sound, onChange: (v) => setField("feedback", "sound", v) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.ToggleField, { label: "\u684C\u9762\u901A\u77E5\uFF08\u684C\u9762\u6A21\u5F0F\u5F39\u7ED3\u679C\uFF09", checked: cfg.feedback.notify, onChange: (v) => setField("feedback", "notify", v) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx("div", { style: { fontSize: 11, opacity: 0.75, lineHeight: 1.5 }, children: "\u6E38\u620F\u6A21\u5F0F\u65E0 Klipper\uFF1A\u9ED8\u8BA4 auto \u5728\u684C\u9762\u6A21\u5F0F\u8D70 Klipper\uFF1B\u6E38\u620F\u6A21\u5F0F\u9700\u628A\u9759\u6001 wl-copy\uFF08\u6216 xclip\uFF09\u653E\u5230\u63D2\u4EF6 bin/ \u76EE\u5F55\uFF0C\u6216\u4F7F\u7528\u5916\u63A5\u952E\u76D8\u89E6\u53D1\u952E\u3002Deck \u624B\u67C4\u8BF7\u5728 Steam \u63A7\u5236\u5668\u5E03\u5C40\u91CC\u628A\u7EC4\u5408\u952E\u6620\u5C04\u6210\u6240\u9009\u89E6\u53D1\u952E\uFF08\u9ED8\u8BA4 F12\uFF09\u3002" }) })] })] }));
}
var index = definePlugin(() => {
    return {
        name: "ORI Deck",
        titleView: SP_JSX.jsx(SP_JSX.Fragment, { children: "ORI Deck" }),
        content: SP_JSX.jsx(Content, {}),
        icon: (SP_JSX.jsxs("svg", { width: "18", height: "18", viewBox: "0 0 24 24", fill: "none", "aria-hidden": "true", children: [SP_JSX.jsx("rect", { x: "9", y: "3", width: "6", height: "11", rx: "3", stroke: "currentColor", strokeWidth: "2" }), SP_JSX.jsx("path", { d: "M5 11a7 7 0 0 0 14 0M12 18v3M8 21h8", stroke: "currentColor", strokeWidth: "2", strokeLinecap: "round" })] })),
        onDismount() {
            // 监听在 Content 的 effect 清理函数中移除
        },
    };
});

export { index as default };
//# sourceMappingURL=index.js.map
