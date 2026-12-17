import {
  ButtonItem,
  DropdownItem,
  PanelSection,
  PanelSectionRow,
  TextField,
  ToggleField,
} from "@decky/ui";
import {
  addEventListener,
  callable,
  definePlugin,
  removeEventListener,
} from "@decky/api";
import { useEffect, useState } from "react";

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

interface ConfigResponse {
  config: PluginConfig;
  engines: string[];
  hotkey_choices: string[];
  clipboard_backends: string[];
}

interface LastResult {
  text: string;
  raw_text: string;
  corrected: boolean;
  clipboard_ok: boolean;
  clipboard_backend: string;
  injected: boolean;
  auto_stopped: boolean;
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

const ENGINE_LABELS: Record<string, string> = {
  aliyun: "阿里云百炼 Paraformer / Qwen-Audio",
  tencent: "腾讯云实时语音识别",
  volcengine: "火山引擎豆包流式识别",
  xfyun: "讯飞实时语音转写",
};

const STATE_LABELS: Record<string, string> = {
  idle: "待机",
  connecting: "连接中",
  recording: "录音中",
  stopping: "收尾中",
  correcting: "LLM 修正中",
};

function Content() {
  const [cfg, setCfg] = useState<PluginConfig | null>(null);
  const [meta, setMeta] = useState<{
    engines: string[];
    hotkey_choices: string[];
    clipboard_backends: string[];
  } | null>(null);
  const [status, setStatus] = useState<StatusPayload | null>(null);
  const [saving, setSaving] = useState(false);
  const [installing, setInstalling] = useState(false);
  const [notice, setNotice] = useState("");
  const [loadError, setLoadError] = useState("");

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
        });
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

  const setField = (section: string, key: string, value: unknown) => {
    setCfg((prev) => {
      if (!prev) return prev;
      const root = prev as unknown as Record<string, Record<string, unknown>>;
      const sec = root[section] || {};
      return { ...prev, [section]: { ...sec, [key]: value } } as unknown as PluginConfig;
    });
  };

  const onSave = async () => {
    if (!cfg || saving) return;
    setSaving(true);
    setNotice("");
    try {
      const resp = await saveConfig(cfg);
      if (resp.ok) {
        if (resp.config) setCfg(resp.config);
        setNotice("已保存，下一次录音生效");
      } else {
        setNotice(resp.message || "保存失败");
      }
    } catch (e) {
      setNotice(`保存失败：${String(e)}`);
    } finally {
      setSaving(false);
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

  return (
    <>
      <PanelSection title="状态">
        <PanelSectionRow>
          <div style={{ fontSize: 12, lineHeight: 1.6 }}>
            <div>
              热键：{cfg.hotkey.key}（{cfg.hotkey.mode === "toggle" ? "切换" : "按住说话"}）
              · 状态：{stateText}
            </div>
            <div>worker：{workerText}</div>
            {status?.interim ? <div>识别中：{status.interim}</div> : null}
            {status?.last_result?.text ? (
              <div>
                最近结果{status.last_result.injected ? "（已粘贴）" : "（未粘贴）"}：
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
              setCfg((prev) => (prev ? { ...prev, engine: option.data } : prev));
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
              <TextField
                label="模型"
                value={cfg.aliyun.model}
                onChange={(e: any) => setField("aliyun", "model", e.target.value)}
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
              <TextField
                label="引擎模型（如 Hy-ASR / 16k_zh_en_2.0）"
                value={cfg.tencent.engine_model_type}
                onChange={(e: any) =>
                  setField("tencent", "engine_model_type", e.target.value)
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
              <TextField
                label="Resource ID"
                value={cfg.volcengine.resource_id}
                onChange={(e: any) => setField("volcengine", "resource_id", e.target.value)}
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
                  { label: "大模型版（rtasr_llm）", data: "llm" },
                  { label: "标准版（rtasr）", data: "std" },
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
                <PanelSectionRow>
                  <TextField
                    label="语种（autodialect / autominor）"
                    value={cfg.xfyun.lang}
                    onChange={(e: any) => setField("xfyun", "lang", e.target.value)}
                  />
                </PanelSectionRow>
              </>
            )}
          </>
        ) : null}
      </PanelSection>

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
            label="修正提示词（留空使用内置；用 {text} 占位）"
            value={cfg.llm.prompt}
            onChange={(e: any) => setField("llm", "prompt", e.target.value)}
          />
        </PanelSectionRow>
      </PanelSection>

      <PanelSection title="热键与录音">
        <PanelSectionRow>
          <DropdownItem
            label="触发键"
            rgOptions={meta.hotkey_choices.map((k) => ({ label: k, data: k }))}
            selectedOption={cfg.hotkey.key}
            onChange={(option: any) => setField("hotkey", "key", option.data)}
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
            label="桌面通知（桌面模式弹结果）"
            checked={cfg.feedback.notify}
            onChange={(v: boolean) => setField("feedback", "notify", v)}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <div style={{ fontSize: 11, opacity: 0.75, lineHeight: 1.5 }}>
            游戏模式无 Klipper：默认 auto 在桌面模式走 Klipper；游戏模式需把静态
            wl-copy（或 xclip）放到插件 bin/ 目录，或使用外接键盘触发键。Deck 手柄请在
            Steam 控制器布局里把组合键映射成所选触发键（默认 F12）。
          </div>
        </PanelSectionRow>
      </PanelSection>
    </>
  );
}

export default definePlugin(() => {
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
      // 监听在 Content 的 effect 清理函数中移除
    },
  };
});
