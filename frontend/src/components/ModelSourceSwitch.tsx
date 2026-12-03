import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { Check, Cloud, Server, SlidersHorizontal } from "lucide-react";
import { api, getSession, isPlanning, observePlanning, type Account } from "../services/api";
import "./model-source.css";

type Source = "cloud" | "local";
type Choice = Source | "default";
type Preference = { selected: Choice; effective: Source; default: Source };
const names = { cloud: "云端 API", local: "本地模型", default: "跟随系统" };

export function ModelSourceSwitch({account, open, toggle, onChange}: {
  account: Account; open: boolean; toggle: () => void; onChange: () => void;
}) {
  const [setting, setSetting] = useState<Preference>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const root = useRef<HTMLDivElement>(null);
  const admin = account.role === "ADMIN";
  const turnInProgress = useSyncExternalStore(observePlanning, isPlanning);
  const revision = useRef(0);
  useEffect(() => {
    const controller = new AbortController();
    const current = revision.current;
    api<Preference>("/api/v1/model-source", {signal: controller.signal})
      .then(value => {if (!controller.signal.aborted && current === revision.current) {setSetting(value); setError("");}})
      .catch(e => {if (!controller.signal.aborted && current === revision.current) setError(e.message);});
    return () => controller.abort();
  }, [account.id, open]);
  const select = async (source: Choice) => {
    if (busy || turnInProgress || source === setting?.selected) return;
    revision.current++;
    setBusy(true); setError("");
    try {
      const value = await api<Preference>("/api/v1/model-source", {
        method: "PUT", body: JSON.stringify({source}),
      });
      if (getSession()?.user.id !== account.id) return;
      setSetting(value);
      if (!admin && !isPlanning() && value.effective !== setting?.effective) onChange();
      root.current?.querySelector("button")?.focus();
    } catch (e) {
      setError(e instanceof Error ? e.message : "模型切换失败，请重试。");
    } finally {setBusy(false);}
  };
  const Icon = setting?.effective === "local" ? Server : Cloud;
  return <div ref={root} className="model-switch">
    <button className="model-trigger" type="button" aria-label={admin ? "切换系统默认模型" : "切换规划模型"}
      aria-expanded={open} aria-controls="model-source-panel" onClick={toggle}>
      <Icon size={16} aria-hidden="true"/><span>{setting ? names[setting.effective] : "模型"}</span>
    </button>
    {open && <section id="model-source-panel" className="top-popover model-popover" role="dialog"
      aria-label={admin ? "系统默认模型" : "我的规划模型"}>
      <header><b>{admin ? "系统默认模型" : "我的规划模型"}</b></header>
      <p>{admin ? "用于跟随系统的账号，从下一段新对话生效。" : "切换生效后，个人规划和家庭共餐会开启新对话。"}</p>
      <div className="model-options" role="group" aria-label="模型来源">
        {((admin ? ["cloud", "local"] : ["default", "cloud", "local"]) as Choice[]).map(source => {
          const Mark = source === "default" ? SlidersHorizontal : source === "cloud" ? Cloud : Server;
          return <button key={source} type="button" disabled={busy || turnInProgress} aria-pressed={setting?.selected === source}
            onClick={() => select(source)}><Mark size={17} aria-hidden="true"/><span><b>{names[source]}</b>
              <small>{source === "default" ? (setting ? "当前为" + names[setting.default] : "使用管理员设置")
                : source === "cloud" ? "使用项目配置的云端 API" : "通过膳食网关调用，推理位置由部署端决定"}</small></span>
            {setting?.selected === source && <Check size={16} aria-hidden="true"/>}</button>;
        })}
      </div>
      {busy && <small role="status">正在切换…</small>}
      {turnInProgress && <small role="status">当前推荐完成后即可切换。</small>}
      {error && <small role="alert">{error}</small>}
    </section>}
  </div>;
}
