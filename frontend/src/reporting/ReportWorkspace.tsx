import { useEffect, useState } from "react";
import { ArrowLeft, ArrowRight, Building2, FileText, UserRoundCheck } from "lucide-react";
import { api } from "../services/api";
import { PersonalNutritionPage } from "./PersonalNutritionPage";
import { GroupNutritionPage } from "./GroupNutritionPage";
import { ReportDetailPage } from "./ReportDetailPage";
import type { Report, ReportSummary } from "./types";
import { formatDateTime } from "./types";

type View = "center" | "personal" | "group" | "detail";

export function NutritionReportPage({ go }: { go: (page: string) => void }) {
  const [view, setView] = useState<View>("center");
  const [report, setReport] = useState<Report | null>(null);
  const [reports, setReports] = useState<ReportSummary[]>([]);
  const [error, setError] = useState("");
  const loadReports = () => api<ReportSummary[]>("/api/v1/nutrition-reports").then(setReports).catch((reason) => setError(String(reason)));
  useEffect(() => { void loadReports(); }, []);
  const openReport = async (id: string) => {
    setError("");
    try { setReport(await api<Report>(`/api/v1/nutrition-reports/${id}`)); setView("detail"); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "无法打开报告"); }
  };
  const created = (value: Report) => { setReport(value); setView("detail"); void loadReports(); };
  if (view === "personal") return <PersonalNutritionPage onBack={() => setView("center")} onCreated={created} go={go} />;
  if (view === "group") return <GroupNutritionPage onBack={() => setView("center")} onCreated={created} />;
  if (view === "detail" && report) return <ReportDetailPage report={report} onBack={() => setView(report.report_type === "PERSONAL" ? "personal" : "group")} onUpdated={created} />;
  return <div className="product-page reporting-page">
    <header className="report-hero"><div><span className="report-eyebrow">健康营养报告中心</span><h1>把每一餐的依据，变成看得见的报告。</h1><p>两条完整路径，汇集档案、食谱结构、执行记录与可交付的报告快照。</p></div></header>
    <div className="report-edition-grid">
      <button className="report-edition-card" onClick={() => setView("personal")}><span className="report-edition-icon"><UserRoundCheck /></span><span className="report-edition-content"><span>个人营养版</span><b>从客户建档到执行跟踪，一条链路完成</b><small>面向一对一个人营养服务场景，串联客户建档、档案解读、配餐、报告交付与执行跟踪。</small></span><ArrowRight /></button>
      <button className="report-edition-card" onClick={() => setView("group")}><span className="report-edition-icon"><Building2 /></span><span className="report-edition-content"><span>团体膳食版</span><b>从客户建档到报表导出，一条链路完成</b><small>面向学校、幼儿园、机构等团体膳食场景，提升食谱录入、配平调整和报表输出效率。</small></span><ArrowRight /></button>
    </div>
    <section className="report-panel"><div className="report-panel-head"><div><h2>已生成的报告</h2><p>每次生成都会保存独立版本，旧版不会被覆盖</p></div><FileText /></div>
      {error && <p className="report-inline-error" role="alert">{error}</p>}
      {reports.length ? <div className="report-history">{reports.map((item) => <button key={item.report_id} onClick={() => void openReport(item.report_id)}><span className="report-history-icon">{item.report_type === "PERSONAL" ? <UserRoundCheck /> : <Building2 />}</span><span><b>{item.report_type === "PERSONAL" ? "个人健康营养报告" : "团体膳食分析报告"}</b><small>{formatDateTime(item.generated_at)} · 第 {item.version} 版</small></span><ArrowRight /></button>)}</div> : <div className="report-empty"><span>◌</span><h3>还没有报告快照</h3><p>选择上方的个人或团体流程，完成数据解读后即可生成。</p></div>}
    </section>
    <button className="report-text-button" onClick={() => go("健康概览")}><ArrowLeft size={16} /> 返回健康概览</button>
  </div>;
}
