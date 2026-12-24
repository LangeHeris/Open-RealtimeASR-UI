import {
  ButtonItem,
  DropdownItem,
  Focusable,
  GamepadButton,
  PanelSection,
  PanelSectionRow,
  TextField,
  ToggleField,
  getFocusNavController,
} from "@decky/ui";
import {
  addEventListener,
  callable,
  definePlugin,
  removeEventListener,
  routerHook,
} from "@decky/api";
import { useEffect, useRef, useState } from "react";
import type { CSSProperties } from "react";

interface AliyunCfg {
  api_key: string;
  model: string;
  disfluency_removal: boolean;
  max_sentence_silence: number;
  vocabulary_id: string;
  language_hints: string;
}

interface TencentCfg {
  app_id: string;
  secret_id: string;
  secret_key: string;
  engine_model_type: string;
}

interface VolcCfg {
  api_key: string;
  app_id: string;
  access_token: string;
  resource_id: string;
  enable_ddc: boolean;
  enable_nonstream: boolean;
}

interface XfyunCfg {
  edition: string;
  app_id: string;
  api_key: string;
  api_secret: string;
  lang: string;
  std_app_id: string;
  std_api_key: string;
  std_lang: string;
  pd: string;
  std_punc: boolean;
  filter_modal: boolean;
  std_filter_modal: boolean;
}

interface LlmCfg {
  enable: boolean;
  base_url: string;
  api_key: string;
  model: string;
  timeout_ms: number;
  prompt: string;
}

interface HotkeyCfg {
  key: string;
  mode: string;
}

interface RecordingCfg {
  auto_stop_seconds: number;
  max_session_seconds: number;
  energy_threshold: number;
}

interface ClipboardCfg {
  backend: string;
}

interface FeedbackCfg {
  sound: boolean;
  notify: boolean;
}

interface PluginConfig {
  engine: string;
  aliyun: AliyunCfg;
  tencent: TencentCfg;
  volcengine: VolcCfg;
  xfyun: XfyunCfg;
  llm: LlmCfg;
  hotkey: HotkeyCfg;
  recording: RecordingCfg;
  clipboard: ClipboardCfg;
  feedback: FeedbackCfg;
}

interface WebConfigInfo {
  running: boolean;
  url: string;
  token: string;
  lan_ip: string;
  port: number;
  ok?: boolean;
  message?: string;
}

interface ConfigResponse {
  config: PluginConfig;
  engines: string[];
  hotkey_choices: string[];
  clipboard_backends: string[];
  default_llm_prompt?: string;
  web?: WebConfigInfo;
}

interface LastResult {
  text: string;
  raw_text: string;
  corrected: boolean;
  clipboard_ok: boolean;
  clipboard_backend: string;
  injected: boolean;
  auto_stopped: boolean;
  at: number;
}

interface WorkerStatus {
  installed: boolean;
  running: boolean;
  message: string;
  bootstrapping?: boolean;
}

interface StatusPayload {
  state: string;
  session_id: number;
  interim: string;
  last_result: LastResult | null;
  last_error: string;
  hotkey: string;
  mode: string;
  hotkey_error: string;
  worker: WorkerStatus | null;
}

interface SaveResponse {
  ok: boolean;
  message?: string;
  config?: PluginConfig;
}

interface ActionResult {
  ok: boolean;
  message: string;
}

const getConfig = callable<[], ConfigResponse>("get_config");
const saveConfig = callable<[PluginConfig], SaveResponse>("save_config");
const getStatus = callable<[], StatusPayload>("get_status");
const setupWorker = callable<[], ActionResult>("setup_worker");
const refreshWebConfig = callable<[], WebConfigInfo>("refresh_web_config");
const startWebConfig = callable<[], WebConfigInfo>("start_web_config");
const stopWebConfig = callable<[], WebConfigInfo>("stop_web_config");

const ENGINE_LABELS: Record<string, string> = {
  aliyun: "阿里云百炼",
  tencent: "腾讯云",
  volcengine: "火山引擎",
  xfyun: "讯飞",
};

const TAB_IDS = ["status", "engine", "llm", "recording"] as const;

const STATE_LABELS: Record<string, string> = {
  idle: "待机",
  connecting: "连接中",
  recording: "录音中",
  stopping: "收尾中",
  correcting: "LLM 修正中",
};

const HOTKEY_LABELS: Record<string, string> = {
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

type DropdownOption = { label: string; data: string };

// 选项名称对齐主分支主程序设置界面的实际候选：
// 腾讯云高级设置直接显示模型 ID；阿里/火山/讯飞使用分类/计费选项名
const TENCENT_MODELS: DropdownOption[] = [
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

const ALIYUN_MODELS: DropdownOption[] = [
  { label: "大模型版 · Qwen Audio", data: "qwen-audio-3.0-asr-flash-streaming" },
  { label: "通用引擎 · Paraformer v2", data: "paraformer-realtime-v2" },
];

const VOLCENGINE_FAMILIES: DropdownOption[] = [
  { label: "豆包大模型 2.0", data: "seedasr" },
  { label: "豆包大模型 1.0", data: "bigasr" },
];

const VOLCENGINE_BILLINGS: DropdownOption[] = [
  { label: "按时长计费", data: "duration" },
  { label: "按并发计费", data: "concurrent" },
];

const XFYUN_STD_LANGS: DropdownOption[] = [
  { label: "中文 / 中英混合", data: "cn" },
  { label: "英文", data: "en" },
];

const parseVolcResource = (resourceId: string): { family: string; billing: string } => {
  const parts = String(resourceId || "").split(".");
  if (parts.length >= 4 && parts[0] === "volc" && parts[2] === "sauc") {
    return { family: parts[1], billing: parts[3] };
  }
  return { family: "seedasr", billing: "duration" };
};

const volcResourceId = (family: string, billing: string) =>
  `volc.${family}.sauc.${billing}`;

const withCurrentOption = (options: DropdownOption[], current: string): DropdownOption[] => {
  if (!current || options.some((o) => o.data === current)) return options;
  return [{ label: `${current}（当前配置）`, data: current }, ...options];
};

const hotkeyLabel = (spec: string) =>
  String(spec || "")
    .split("+")
    .map((part) => part.trim())
    .filter(Boolean)
    .map((part) => HOTKEY_LABELS[part] || part)
    .join(" + ");

const splitHotkey = (spec: string): { primary: string; combo: string } => {
  const parts = String(spec || "")
    .split("+")
    .map((part) => part.trim())
    .filter((part) => Boolean(part) && Boolean(HOTKEY_LABELS[part]));
  const primary = parts[0] || "DECK_L4";
  const combo = parts.find((part, index) => index > 0 && part !== primary) || "";
  return { primary, combo };
};

function Content() {
  const [cfg, setCfg] = useState<PluginConfig | null>(null);
  const [meta, setMeta] = useState<{
    engines: string[];
    hotkey_choices: string[];
    clipboard_backends: string[];
    default_llm_prompt: string;
  } | null>(null);
  const [status, setStatus] = useState<StatusPayload | null>(null);
  const [webInfo, setWebInfo] = useState<WebConfigInfo | null>(null);
  const [confirmingWeb, setConfirmingWeb] = useState(false);
  const [webBusy, setWebBusy] = useState(false);
  const [saving, setSaving] = useState(false);
  const [installing, setInstalling] = useState(false);
  const [notice, setNotice] = useState("");
  const [loadError, setLoadError] = useState("");
  const [activeTab, setActiveTab] = useState("status");
  const [focusedTab, setFocusedTab] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const [configResp, statusResp] = await Promise.all([
          getConfig(),
          getStatus(),
        ]);
        if (!alive) return;
        setCfg(configResp.config);
        setMeta({
          engines: configResp.engines,
          hotkey_choices: configResp.hotkey_choices,
          clipboard_backends: configResp.clipboard_backends,
          default_llm_prompt: configResp.default_llm_prompt || "",
        });
        if (configResp.web) setWebInfo(configResp.web);
        setStatus(statusResp);
      } catch (e) {
        if (alive) setLoadError(`读取配置失败：${String(e)}`);
      }
    })();
    const listener = addEventListener<[payload: StatusPayload]>(
      "ori_deck_state",
      (payload) => {
        setStatus(payload);
      },
    );
    return () => {
      alive = false;
      removeEventListener("ori_deck_state", listener);
    };
  }, []);

  useEffect(() => {
    const switchTab = (dir: -1 | 1) => {
      setActiveTab((cur) => {
        const idx = TAB_IDS.indexOf(cur as (typeof TAB_IDS)[number]);
        if (dir < 0) return TAB_IDS[(idx <= 0 ? TAB_IDS.length : idx) - 1];
        return TAB_IDS[(idx + 1) % TAB_IDS.length];
      });
    };

    // 原始按键事件有明确的按下/抬起边沿，长按 L1/R1 不会连续翻页。
    let unregisterRaw: (() => void) | null = null;
    let heldLeft = false;
    let heldRight = false;
    try {
      const input = (window as any).SteamClient?.Input;
      if (input && typeof input.RegisterForControllerInputMessages === "function") {
        const reg = input.RegisterForControllerInputMessages(
          (_controllerIndex: number, button: number, pressed: boolean) => {
            if (button === 30) {
              if (pressed && !heldLeft) {
                heldLeft = true;
                switchTab(-1);
              } else if (!pressed) {
                heldLeft = false;
              }
            } else if (button === 31) {
              if (pressed && !heldRight) {
                heldRight = true;
                switchTab(1);
              } else if (!pressed) {
                heldRight = false;
              }
            }
          },
        );
        if (reg && typeof reg.unregister === "function") {
          unregisterRaw = () => reg.unregister();
        }
      }
    } catch (e) {
      console.warn("ORI Deck 原始肩键监听注册失败", e);
    }

    const nav = getFocusNavController();
    let restoreCatchAll: (() => void) | null = null;
    let lastFallbackAt = 0;
    if (nav && typeof nav.SetCatchAllGamepadInput === "function") {
      const previous = nav.m_fnCatchAllGamepadInput || null;
      const handler = (button?: number) => {
        if (button !== GamepadButton.BUMPER_LEFT && button !== GamepadButton.BUMPER_RIGHT) {
          return false;
        }
        if (!unregisterRaw) {
          const now = Date.now();
          if (now - lastFallbackAt > 500) {
            lastFallbackAt = now;
            switchTab(button === GamepadButton.BUMPER_LEFT ? -1 : 1);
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
      } catch (e) {
        console.warn("ORI Deck 肩键拦截注册失败", e);
      }
    }

    return () => {
      if (unregisterRaw) unregisterRaw();
      if (restoreCatchAll) {
        try {
          restoreCatchAll();
        } catch (e) {
          console.warn("ORI Deck 肩键监听清理失败", e);
        }
      }
    };
  }, []);

  const setField = (section: string, key: string, value: unknown) => {
    setCfg((prev) => {
      if (!prev) return prev;
      const root = prev as unknown as Record<string, Record<string, unknown>>;
      const sec = root[section] || {};
      return { ...prev, [section]: { ...sec, [key]: value } } as unknown as PluginConfig;
    });
  };

  const persistConfig = async (nextCfg: PluginConfig, okMessage: string) => {
    setSaving(true);
    setNotice("");
    try {
      const resp = await saveConfig(nextCfg);
      if (resp.ok) {
        if (resp.config) setCfg(resp.config);
        setNotice(okMessage);
      } else {
        setNotice(resp.message || "保存失败");
      }
    } catch (e) {
      setNotice(`保存失败：${String(e)}`);
    } finally {
      setSaving(false);
    }
  };

  const onSave = async () => {
    if (!cfg || saving) return;
    await persistConfig(cfg, "已保存，下一次录音生效");
  };

  const onStartWeb = async () => {
    if (webBusy) return;
    setWebBusy(true);
    try {
      const info = await startWebConfig();
      setWebInfo(info);
      setConfirmingWeb(false);
      setNotice(info.message || (info.running ? "局域网配置服务已启动" : "启动失败"));
    } catch (e) {
      setNotice(`启动失败：${String(e)}`);
    } finally {
      setWebBusy(false);
    }
  };

  const onStopWeb = async () => {
    if (webBusy) return;
    setWebBusy(true);
    try {
      const info = await stopWebConfig();
      setWebInfo(info);
      setConfirmingWeb(false);
      setNotice(info.message || "局域网配置服务已停止");
    } catch (e) {
      setNotice(`停止失败：${String(e)}`);
    } finally {
      setWebBusy(false);
    }
  };

  const onRefreshWeb = async () => {
    try {
      const info = await refreshWebConfig();
      setWebInfo(info);
    } catch (e) {
      setNotice(`刷新访问地址失败：${String(e)}`);
    }
  };

  const onSetupWorker = async () => {
    if (installing) return;
    setInstalling(true);
    setNotice("正在创建 worker 运行环境并安装 numpy / websockets…");
    try {
      const resp = await setupWorker();
      setNotice(resp.message || (resp.ok ? "依赖已安装" : "安装失败"));
    } catch (e) {
      setNotice(`安装失败：${String(e)}`);
    } finally {
      setInstalling(false);
    }
  };

  if (loadError) {
    return (
      <PanelSection title="ORI Deck">
        <PanelSectionRow>
          <div style={{ color: "#ff8a80", fontSize: 12 }}>{loadError}</div>
        </PanelSectionRow>
      </PanelSection>
    );
  }

  if (!cfg || !meta) {
    return (
      <PanelSection title="ORI Deck">
        <PanelSectionRow>
          <div style={{ fontSize: 12 }}>正在读取配置…</div>
        </PanelSectionRow>
      </PanelSection>
    );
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
  const setHotkeyKey = (primary: string, combo: string) => {
    setField("hotkey", "key", combo && combo !== primary ? `${primary}+${combo}` : primary);
  };

  const tabs = [
    {
      id: "status",
      title: "状态",
      content: (
        <>
          <PanelSection title="运行状态">
            <PanelSectionRow>
              <div style={{ fontSize: 12, lineHeight: 1.6 }}>
                <div>
                  热键：{hotkeyLabel(cfg.hotkey.key)}（{cfg.hotkey.mode === "toggle" ? "切换" : "按住说话"}）
                  · 状态：{stateText}
                </div>
                <div>worker：{workerText}</div>
                {status?.interim ? <div>识别中：{status.interim}</div> : null}
                {status?.last_result?.text ? (
                  <div>
                    最近结果{status.last_result.injected
                      ? "（已粘贴）"
                      : status.last_result.clipboard_ok
                        ? "（已复制，未粘贴）"
                        : "（未粘贴）"}：
                    {status.last_result.text}
                  </div>
                ) : null}
                {status?.last_error ? (
                  <div style={{ color: "#ff8a80" }}>错误：{status.last_error}</div>
                ) : null}
                {status?.hotkey_error ? (
                  <div style={{ color: "#ffb74d" }}>{status.hotkey_error}</div>
                ) : null}
                {worker?.message && !worker.running ? (
                  <div style={{ opacity: 0.8 }}>{worker.message}</div>
                ) : null}
              </div>
            </PanelSectionRow>
            {worker && !worker.installed ? (
              <PanelSectionRow>
                <ButtonItem layout="below" onClick={onSetupWorker}>
                  {workerBusy ? "正在安装依赖…" : "安装识别依赖（numpy / websockets）"}
                </ButtonItem>
              </PanelSectionRow>
            ) : null}
          </PanelSection>

          <PanelSection title="局域网配置服务">
        {webInfo?.running ? (
          <>
            <PanelSectionRow>
              <div style={{ fontSize: 12, lineHeight: 1.7, userSelect: "text" }}>
                <div>
                  访问地址：
                  <span style={{ fontFamily: "monospace", fontSize: 14, color: "#8ec5ff" }}>
                    {webInfo.url}
                  </span>
                </div>
                <div>
                  访问码（6 位数字）：
                  <span
                    style={{
                      fontFamily: "monospace",
                      fontSize: 18,
                      fontWeight: 700,
                      letterSpacing: 2,
                    }}
                  >
                    {webInfo.token}
                  </span>
                </div>
              </div>
            </PanelSectionRow>
            <PanelSectionRow>
              <div style={{ fontSize: 11, opacity: 0.75, lineHeight: 1.5 }}>
                在同一 Wi-Fi 下，用手机或电脑浏览器访问上述地址并输入访问码，即可管理识别引擎、密钥及高级参数。
                配置保存后于下一次录音生效；建议仅在可信网络中临时使用，完成后及时停止服务。
              </div>
            </PanelSectionRow>
            <PanelSectionRow>
              <ButtonItem layout="below" onClick={onRefreshWeb}>
                刷新访问地址
              </ButtonItem>
            </PanelSectionRow>
            <PanelSectionRow>
              <ButtonItem layout="below" onClick={onStopWeb}>
                {webBusy ? "正在停止…" : "停止服务"}
              </ButtonItem>
            </PanelSectionRow>
          </>
        ) : confirmingWeb ? (
          <>
            <PanelSectionRow>
              <div style={{ fontSize: 12, lineHeight: 1.6, color: "#ffb74d" }}>
                安全提示：启动后将在当前局域网内以 HTTP 明文提供配置页面，可读取和修改云端引擎密钥。
                请仅在可信网络中临时使用，完成后及时停止服务。
              </div>
            </PanelSectionRow>
            <PanelSectionRow>
              <ButtonItem layout="below" onClick={onStartWeb}>
                {webBusy ? "正在启动…" : "确认启动"}
              </ButtonItem>
            </PanelSectionRow>
            <PanelSectionRow>
              <ButtonItem layout="below" onClick={() => setConfirmingWeb(false)}>
                取消
              </ButtonItem>
            </PanelSectionRow>
          </>
        ) : (
          <>
            <PanelSectionRow>
              <div style={{ fontSize: 12, lineHeight: 1.6 }}>
                配置服务默认关闭。如需从手机或电脑编辑密钥与参数，请手动启动。
              </div>
            </PanelSectionRow>
            <PanelSectionRow>
              <ButtonItem layout="below" onClick={() => setConfirmingWeb(true)}>
                启动局域网配置服务…
              </ButtonItem>
            </PanelSectionRow>
          </>
        )}
          </PanelSection>
        </>
      ),
    },
    {
      id: "engine",
      title: "引擎",
      content: (
        <PanelSection title="云端识别引擎">
        <PanelSectionRow>
          <DropdownItem
            label="当前引擎"
            rgOptions={meta.engines.map((e) => ({
              label: ENGINE_LABELS[e] || e,
              data: e,
            }))}
            selectedOption={cfg.engine}
            onChange={(option: any) => {
              if (!cfg) return;
              const nextEngine = String(option.data || "");
              if (!nextEngine || nextEngine === cfg.engine) return;
              const nextCfg = { ...cfg, engine: nextEngine };
              setCfg(nextCfg);
              void persistConfig(
                nextCfg,
                `已切换引擎：${ENGINE_LABELS[nextEngine] || nextEngine}（已保存）`,
              );
            }}
          />
        </PanelSectionRow>
        {cfg.engine === "aliyun" ? (
          <>
            <PanelSectionRow>
              <TextField
                label="百炼 API Key"
                bIsPassword
                value={cfg.aliyun.api_key}
                onChange={(e: any) => setField("aliyun", "api_key", e.target.value)}
              />
            </PanelSectionRow>
            <PanelSectionRow>
              <DropdownItem
                label="模型"
                rgOptions={withCurrentOption(ALIYUN_MODELS, cfg.aliyun.model)}
                selectedOption={cfg.aliyun.model}
                onChange={(option: any) => setField("aliyun", "model", option.data)}
              />
            </PanelSectionRow>
            <PanelSectionRow>
              <ToggleField
                label="过滤语气词"
                checked={cfg.aliyun.disfluency_removal}
                onChange={(v: boolean) => setField("aliyun", "disfluency_removal", v)}
              />
            </PanelSectionRow>
            <PanelSectionRow>
              <TextField
                label="断句静音阈值 (ms)"
                value={String(cfg.aliyun.max_sentence_silence)}
                onChange={(e: any) =>
                  setField("aliyun", "max_sentence_silence", Number(e.target.value) || 800)
                }
              />
            </PanelSectionRow>
          </>
        ) : null}
        {cfg.engine === "tencent" ? (
          <>
            <PanelSectionRow>
              <TextField
                label="AppID"
                value={cfg.tencent.app_id}
                onChange={(e: any) => setField("tencent", "app_id", e.target.value)}
              />
            </PanelSectionRow>
            <PanelSectionRow>
              <TextField
                label="SecretId"
                value={cfg.tencent.secret_id}
                onChange={(e: any) => setField("tencent", "secret_id", e.target.value)}
              />
            </PanelSectionRow>
            <PanelSectionRow>
              <TextField
                label="SecretKey"
                bIsPassword
                value={cfg.tencent.secret_key}
                onChange={(e: any) => setField("tencent", "secret_key", e.target.value)}
              />
            </PanelSectionRow>
            <PanelSectionRow>
              <DropdownItem
                label="模型"
                rgOptions={withCurrentOption(TENCENT_MODELS, cfg.tencent.engine_model_type)}
                selectedOption={cfg.tencent.engine_model_type}
                onChange={(option: any) =>
                  setField("tencent", "engine_model_type", option.data)
                }
              />
            </PanelSectionRow>
          </>
        ) : null}
        {cfg.engine === "volcengine" ? (
          <>
            <PanelSectionRow>
              <TextField
                label="API Key（新版单密钥）"
                bIsPassword
                value={cfg.volcengine.api_key}
                onChange={(e: any) => setField("volcengine", "api_key", e.target.value)}
              />
            </PanelSectionRow>
            <PanelSectionRow>
              <TextField
                label="App ID（旧版双密钥）"
                value={cfg.volcengine.app_id}
                onChange={(e: any) => setField("volcengine", "app_id", e.target.value)}
              />
            </PanelSectionRow>
            <PanelSectionRow>
              <TextField
                label="Access Token（旧版双密钥）"
                bIsPassword
                value={cfg.volcengine.access_token}
                onChange={(e: any) => setField("volcengine", "access_token", e.target.value)}
              />
            </PanelSectionRow>
            <PanelSectionRow>
              <DropdownItem
                label="模型"
                rgOptions={withCurrentOption(VOLCENGINE_FAMILIES, volcModel.family)}
                selectedOption={volcModel.family}
                onChange={(option: any) =>
                  setField(
                    "volcengine",
                    "resource_id",
                    volcResourceId(option.data, volcModel.billing),
                  )
                }
              />
            </PanelSectionRow>
            <PanelSectionRow>
              <DropdownItem
                label="计费方式"
                rgOptions={withCurrentOption(VOLCENGINE_BILLINGS, volcModel.billing)}
                selectedOption={volcModel.billing}
                onChange={(option: any) =>
                  setField(
                    "volcengine",
                    "resource_id",
                    volcResourceId(volcModel.family, option.data),
                  )
                }
              />
            </PanelSectionRow>
          </>
        ) : null}
        {cfg.engine === "xfyun" ? (
          <>
            <PanelSectionRow>
              <DropdownItem
                label="讯飞版本"
                rgOptions={[
                  { label: "实时语音转写大模型", data: "llm" },
                  { label: "实时语音转写标准版", data: "std" },
                ]}
                selectedOption={cfg.xfyun.edition}
                onChange={(option: any) => setField("xfyun", "edition", option.data)}
              />
            </PanelSectionRow>
            {cfg.xfyun.edition === "std" ? (
              <>
                <PanelSectionRow>
                  <TextField
                    label="标准版 AppID"
                    value={cfg.xfyun.std_app_id}
                    onChange={(e: any) => setField("xfyun", "std_app_id", e.target.value)}
                  />
                </PanelSectionRow>
                <PanelSectionRow>
                  <TextField
                    label="标准版 APIKey"
                    bIsPassword
                    value={cfg.xfyun.std_api_key}
                    onChange={(e: any) => setField("xfyun", "std_api_key", e.target.value)}
                  />
                </PanelSectionRow>
                <PanelSectionRow>
                  <DropdownItem
                    label="语种"
                    rgOptions={withCurrentOption(XFYUN_STD_LANGS, cfg.xfyun.std_lang)}
                    selectedOption={cfg.xfyun.std_lang}
                    onChange={(option: any) => setField("xfyun", "std_lang", option.data)}
                  />
                </PanelSectionRow>
              </>
            ) : (
              <>
                <PanelSectionRow>
                  <TextField
                    label="AppID"
                    value={cfg.xfyun.app_id}
                    onChange={(e: any) => setField("xfyun", "app_id", e.target.value)}
                  />
                </PanelSectionRow>
                <PanelSectionRow>
                  <TextField
                    label="APIKey"
                    bIsPassword
                    value={cfg.xfyun.api_key}
                    onChange={(e: any) => setField("xfyun", "api_key", e.target.value)}
                  />
                </PanelSectionRow>
                <PanelSectionRow>
                  <TextField
                    label="APISecret"
                    bIsPassword
                    value={cfg.xfyun.api_secret}
                    onChange={(e: any) => setField("xfyun", "api_secret", e.target.value)}
                  />
                </PanelSectionRow>
              </>
            )}
          </>
        ) : null}
        </PanelSection>
      ),
    },
    {
      id: "llm",
      title: "LLM",
      content: (
        <PanelSection title="LLM 文本修正">
        <PanelSectionRow>
          <ToggleField
            label="启用 LLM 修正（粘贴前处理）"
            checked={cfg.llm.enable}
            onChange={(v: boolean) => setField("llm", "enable", v)}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <TextField
            label="接口地址 base_url"
            value={cfg.llm.base_url}
            onChange={(e: any) => setField("llm", "base_url", e.target.value)}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <TextField
            label="API Key"
            bIsPassword
            value={cfg.llm.api_key}
            onChange={(e: any) => setField("llm", "api_key", e.target.value)}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <TextField
            label="模型"
            value={cfg.llm.model}
            onChange={(e: any) => setField("llm", "model", e.target.value)}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <TextField
            label="超时 (ms)"
            value={String(cfg.llm.timeout_ms)}
            onChange={(e: any) =>
              setField("llm", "timeout_ms", Number(e.target.value) || 3000)
            }
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <TextField
            label="修正提示词（需含 {text} 占位）"
            value={cfg.llm.prompt}
            onChange={(e: any) => setField("llm", "prompt", e.target.value)}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <ButtonItem
            layout="below"
            onClick={() => setField("llm", "prompt", meta.default_llm_prompt)}
          >
            恢复主程序内置提示词
          </ButtonItem>
        </PanelSectionRow>
        </PanelSection>
      ),
    },
    {
      id: "recording",
      title: "热键",
      content: (
        <PanelSection title="热键与录音">
        <PanelSectionRow>
          <DropdownItem
            label="触发键（Deck 手柄）"
            rgOptions={meta.hotkey_choices.map((k) => ({ label: hotkeyLabel(k), data: k }))}
            selectedOption={primaryHotkey}
            onChange={(option: any) => {
              const nextPrimary = option.data as string;
              setHotkeyKey(nextPrimary, comboHotkey === nextPrimary ? "" : comboHotkey);
            }}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <DropdownItem
            label="组合键（可选，需同时按住）"
            rgOptions={[
              { label: "无（单键触发）", data: "" },
              ...meta.hotkey_choices
                .filter((k) => k !== primaryHotkey)
                .map((k) => ({ label: hotkeyLabel(k), data: k })),
            ]}
            selectedOption={comboHotkey}
            onChange={(option: any) => setHotkeyKey(primaryHotkey, option.data as string)}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <DropdownItem
            label="触发方式"
            rgOptions={[
              { label: "按住说话，松手结束", data: "hold" },
              { label: "按一下开始，再按一下结束", data: "toggle" },
            ]}
            selectedOption={cfg.hotkey.mode}
            onChange={(option: any) => setField("hotkey", "mode", option.data)}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <TextField
            label="静音自动结束 (秒)"
            value={String(cfg.recording.auto_stop_seconds)}
            onChange={(e: any) =>
              setField("recording", "auto_stop_seconds", Number(e.target.value) || 0)
            }
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <TextField
            label="最长录音 (秒)"
            value={String(cfg.recording.max_session_seconds)}
            onChange={(e: any) =>
              setField("recording", "max_session_seconds", Number(e.target.value) || 60)
            }
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <DropdownItem
            label="剪贴板写入方式"
            rgOptions={meta.clipboard_backends.map((b) => ({ label: b, data: b }))}
            selectedOption={cfg.clipboard.backend}
            onChange={(option: any) => setField("clipboard", "backend", option.data)}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <ToggleField
            label="提示音（开始/完成/出错）"
            checked={cfg.feedback.sound}
            onChange={(v: boolean) => setField("feedback", "sound", v)}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <ToggleField
            label="状态通知（录音中/识别结果，游戏模式也会显示）"
            checked={cfg.feedback.notify}
            onChange={(v: boolean) => setField("feedback", "notify", v)}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <div style={{ fontSize: 11, opacity: 0.75, lineHeight: 1.5 }}>
            剪贴板默认 auto：桌面模式走 Klipper，游戏模式自动使用系统 Python（Tkinter/GTK）
            写入 X11 剪贴板（无需安装 wl-copy/xclip）。触发键直接监听 Steam Deck 内置手柄的
            背键 / 肩键 / 触摸板原始输入，无需在 Steam 控制器布局里映射为键盘键；
            可再选一个组合键，需同时按住两个键才触发；按键事件仍会同时传给当前应用或游戏。
            游戏模式录音时屏幕顶部会显示「正在录音」浮层，结束后显示识别结果；桌面模式焦点在
            桌面背景时只复制不自动粘贴，资源管理器地址栏和文本输入框仍会自动粘贴。
          </div>
        </PanelSectionRow>
        </PanelSection>
      ),
    },
  ];

  const activeTabContent =
    tabs.find((tab) => tab.id === activeTab)?.content ?? tabs[0].content;

  return (
    <>
      <PanelSection>
        <PanelSectionRow>
          <div style={{ display: "flex", alignItems: "center", gap: 6, width: "100%" }}>
            <span
              style={{
                flex: "0 0 auto",
                fontSize: 10,
                fontWeight: 700,
                lineHeight: 1,
                padding: "5px 5px",
                borderRadius: 5,
                background: "rgba(255, 255, 255, 0.16)",
                color: "rgba(255, 255, 255, 0.85)",
              }}
            >
              L1
            </span>
            <Focusable
              flow-children="row"
              style={{ display: "flex", gap: 6, flex: 1, minWidth: 0 }}
            >
              {tabs.map((tab) => {
                const active = tab.id === activeTab;
                const focused = tab.id === focusedTab;
                return (
                  <Focusable
                    key={tab.id}
                    preferredFocus={active}
                    focusClassName="ori-deck-tab-focus"
                    onFocus={() => setFocusedTab(tab.id)}
                    onBlur={() => setFocusedTab((cur) => (cur === tab.id ? null : cur))}
                    onGamepadFocus={() => setFocusedTab(tab.id)}
                    onGamepadBlur={() => setFocusedTab((cur) => (cur === tab.id ? null : cur))}
                    onClick={() => setActiveTab(tab.id)}
                    onActivate={() => setActiveTab(tab.id)}
                    style={{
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
                    }}
                  >
                    {tab.title}
                  </Focusable>
                );
              })}
            </Focusable>
            <span
              style={{
                flex: "0 0 auto",
                fontSize: 10,
                fontWeight: 700,
                lineHeight: 1,
                padding: "5px 5px",
                borderRadius: 5,
                background: "rgba(255, 255, 255, 0.16)",
                color: "rgba(255, 255, 255, 0.85)",
              }}
            >
              R1
            </span>
          </div>
        </PanelSectionRow>
      </PanelSection>
      {activeTabContent}
      <PanelSection>
        <PanelSectionRow>
          <ButtonItem layout="below" onClick={onSave}>
            {saving ? "正在保存…" : "保存配置"}
          </ButtonItem>
        </PanelSectionRow>
        {notice ? (
          <PanelSectionRow>
            <div style={{ fontSize: 11, opacity: 0.85 }}>{notice}</div>
          </PanelSectionRow>
        ) : null}
      </PanelSection>
    </>
  );
}

const OVERLAY_ACTIVE_STATES = ["connecting", "recording", "stopping", "correcting"];

const overlayBoxStyle: CSSProperties = {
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
  const [status, setStatus] = useState<StatusPayload | null>(null);
  const [banner, setBanner] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const prevStateRef = useRef("");
  const seenResultAtRef = useRef<number | null>(null);

  useEffect(() => {
    let alive = true;
    const listener = addEventListener<[StatusPayload]>("ori_deck_state", (payload) => {
      if (!alive) return;
      const prev = prevStateRef.current;
      prevStateRef.current = payload.state;
      setStatus(payload);
      const at = payload.last_result?.at ?? null;
      if (payload.state === "idle") {
        if (prev && prev !== "idle") {
          if (payload.last_error) {
            setBanner({ kind: "err", text: payload.last_error });
          } else if (at !== null && at !== seenResultAtRef.current) {
            setBanner(
              payload.last_result?.text
                ? { kind: "ok", text: payload.last_result.text }
                : { kind: "err", text: "未识别到内容" },
            );
          }
        }
        if (at !== null) seenResultAtRef.current = at;
      }
    });
    return () => {
      alive = false;
      removeEventListener("ori_deck_state", listener);
    };
  }, []);

  useEffect(() => {
    if (!banner) return;
    const timer = setTimeout(() => setBanner(null), 6000);
    return () => clearTimeout(timer);
  }, [banner]);

  const state = status?.state || "idle";
  const active = OVERLAY_ACTIVE_STATES.includes(state);
  if (!active && !banner) return null;

  let title = "";
  let detail = "";
  if (state === "connecting") {
    title = "正在连接识别服务…";
  } else if (state === "recording") {
    title = "正在录音";
    detail =
      status?.interim ||
      (status?.mode === "toggle" ? "再按一次触发键结束" : "松开触发键结束");
  } else if (state === "stopping") {
    title = "正在识别…";
  } else if (state === "correcting") {
    title = "正在修正文本…";
  }

  return (
    <div
      style={{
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
      }}
    >
      {active ? (
        <div style={overlayBoxStyle}>
          <div>
            {state === "recording" ? (
              <span
                style={{
                  display: "inline-block",
                  width: 9,
                  height: 9,
                  borderRadius: "50%",
                  background: "#ff5252",
                  marginRight: 8,
                  verticalAlign: "middle",
                }}
              />
            ) : null}
            {title}
          </div>
          {detail ? (
            <div style={{ marginTop: 4, fontSize: 13, fontWeight: 400, opacity: 0.9 }}>
              {detail}
            </div>
          ) : null}
        </div>
      ) : null}
      {banner ? (
        <div
          style={{
            ...overlayBoxStyle,
            borderColor:
              banner.kind === "ok" ? "rgba(129, 199, 132, 0.85)" : "rgba(239, 83, 80, 0.85)",
            maxWidth: "72vw",
          }}
        >
          <div style={{ fontSize: 12, fontWeight: 500, opacity: 0.8, marginBottom: 2 }}>
            {banner.kind === "ok" ? "识别完成" : "识别出错"}
          </div>
          <div style={{ fontSize: 15, fontWeight: 500, whiteSpace: "pre-wrap", wordBreak: "break-word" }}>
            {banner.text}
          </div>
        </div>
      ) : null}
    </div>
  );
}

export default definePlugin(() => {
  try {
    routerHook.addGlobalComponent("OriDeckStatusOverlay", GlobalStatusOverlay);
  } catch (e) {
    console.warn("ORI Deck 全局浮层注册失败", e);
  }
  return {
    name: "ORI Deck",
    titleView: <>ORI Deck</>,
    content: <Content />,
    icon: (
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" aria-hidden="true">
        <rect x="9" y="3" width="6" height="11" rx="3" stroke="currentColor" strokeWidth="2" />
        <path d="M5 11a7 7 0 0 0 14 0M12 18v3M8 21h8" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
      </svg>
    ),
    onDismount() {
      try {
        routerHook.removeGlobalComponent("OriDeckStatusOverlay");
      } catch (e) {
        console.warn("ORI Deck 全局浮层移除失败", e);
      }
    },
  };
});
