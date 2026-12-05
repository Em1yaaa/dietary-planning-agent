import { useEffect, useState } from "react";
import { ArrowLeft, ArrowRight, ClipboardCheck, FileText, HeartPulse } from "lucide-react";
import { api } from "../services/api";
import { DietTrendChart, EmptyAnalyticsState, FoodStructureChart, HealthMetricTrendChart, NutritionRadar } from "./Charts";
import type { PersonalData, Report, Subject } from "./types";
import { sortMeals } from "./types";

const stages = ["客户建档", "档案解读", "智能配餐", "报告交付", "执行跟踪"];

export function PersonalNutritionPage({ onBack, onCreated, go }: { onBack: () => void; onCreated: (report: Report) => void; go: (page: string) => void }) {
  const [subjects, setSubjects] = useState<Subject[]>([]);
  const [subjectId, setSubjectId] = useState("self");
  const [data, setData] = useState<PersonalData | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [feedback, setFeedback] = useState<Record<string, string>>({});
  useEffect(() => { api<Subject[]>("/api/v1/analytics/subjects").then(setSubjects).catch((reason) => setError(String(reason))); }, []);
  const load = () => { setLoading(true); api<PersonalData>(`/api/v1/analytics/personal/${encodeURIComponent(subjectId)}`).then(setData).catch((reason) => setError(String(reason))).finally(() => setLoading(false)); };
  useEffect(load, [subjectId]);
  const record = async (planId: string, mealId: string, status: "DONE" | "SKIPPED" | "ADJUSTED") => {
    setBusy(true); setError("");
    try { await api("/api/v1/plan-executions", { method: "POST", body: JSON.stringify({ plan_id: planId, meal_id: mealId, status, feedback: feedback[mealId] || null }) }); load(); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "记录失败"); }
    finally { setBusy(false); }
  };
  const generate = async () => {
    setBusy(true); setError("");
    try { onCreated(await api<Report>("/api/v1/nutrition-reports", { method: "POST", body: JSON.stringify({ report_type: "PERSONAL", subject_id: subjectId }) })); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "报告生成失败"); }
    finally { setBusy(false); }
  };
  return <div className="product-page reporting-page">
    <button className="report-back" onClick={onBack}><ArrowLeft size={17} /> 报告中心</button>
    <header className="report-hero"><div><span className="report-eyebrow">个人营养版</span><h1>从档案到每一餐的执行。</h1><p>选择报告对象，查看真实饮食结构，并记录计划执行情况。</p></div><button className="report-primary" onClick={() => void generate()} disabled={busy || loading || !data}><FileText size={17} /> {busy ? "处理中…" : "生成个人报告"}</button></header>
    <div className="report-stage-line">{stages.map((stage, index) => <div key={stage}><span>{index + 1}</span>{stage}</div>)}</div>
    <div className="report-toolbar"><label>报告对象 <select value={subjectId} onChange={(event) => setSubjectId(event.target.value)}>{subjects.map((item) => <option key={item.id} value={item.id}>{item.display_name} · {item.relationship}</option>)}</select></label><span>每位家庭成员的报告独立保存，不会混用账户本人的膳食计划。</span></div>
    {error && <p className="report-inline-error" role="alert">{error}</p>}
    {loading || !data ? <div className="report-loading" role="status">正在读取档案与方案…</div> : <>
      <div className="report-metric-grid"><article><HeartPulse /><span>报告对象</span><b>{data.profile.display_name}</b><small>{data.profile.relationship}</small></article><article><ClipboardCheck /><span>已分析餐次</span><b>{data.structure.meal_count} 餐</b><small>{data.structure.dish_count} 道菜</small></article><article><FileText /><span>已保存方案</span><b>{data.plans.length} 份</b><small>仅统计当前对象关联方案</small></article><article><ClipboardCheck /><span>完成记录</span><b>{data.execution_summary.completed} 餐</b><small>共记录 {data.execution_summary.recorded} 餐</small></article></div>
      <div className="report-two-col"><section className="report-panel"><div className="report-panel-head"><div><h2>健康档案解读</h2><p>仅呈现已录入、已确认的信息</p></div></div><div className="report-profile-facts">{data.profile.age != null && <div><span>年龄</span><b>{data.profile.age} 岁</b></div>}{data.profile.sex && <div><span>性别</span><b>{data.profile.sex}</b></div>}{data.profile.height_cm != null && <div><span>身高</span><b>{data.profile.height_cm} cm</b></div>}{data.profile.weight_kg != null && <div><span>体重</span><b>{data.profile.weight_kg} kg</b></div>}<div><span>健康目标</span><b>{data.profile.goals?.join("、") || "未记录"}</b></div><div><span>健康状态</span><b>{data.profile.health_status?.join("、") || "未记录"}</b></div><div><span>过敏食材</span><b>{data.profile.allergies?.join("、") || "未记录"}</b></div><div><span>忌口</span><b>{data.profile.dislikes?.join("、") || "未记录"}</b></div>{data.profile.bmi != null && <div><span>已录入 / 计算 BMI</span><b>{data.profile.bmi}</b></div>}{Object.entries(data.profile.reported_metrics || {}).map(([key, value]) => <div key={key}><span>原始体检记录 · {key}</span><b>{value}</b></div>)}</div></section>
        <section className="report-panel"><div className="report-panel-head"><div><h2>健康关注与饮食建议</h2><p>关联已审核规则，不作医疗诊断</p></div></div>{data.focus.length ? <div className="report-focus-list">{data.focus.map((item) => <article key={item.title}><b>{item.title}</b><p>{item.suggestion || "请结合健康档案制定饮食安排"}</p><small>依据：{item.basis}</small></article>)}</div> : <EmptyAnalyticsState title="暂无匹配的审核规则" text="可在健康档案补充目标或确认体检指标，报告不会臆造医学建议。" />}</section></div>
      <div className="report-two-col"><section className="report-panel"><div className="report-panel-head"><div><h2>健康指标概览</h2><p>只读取用户确认的体检记录</p></div></div>{data.metrics.length ? <div className="report-metric-list">{data.metrics.map((item) => <div key={`${item.metric_code}-${item.sample_date || ""}-${item.value_numeric}`}><b>{item.metric_name || item.metric_code}</b><strong>{item.value_numeric ?? "数值缺失"} {item.unit || ""}</strong><span>{item.abnormal_flag === "HIGH" ? "偏高" : item.abnormal_flag === "LOW" ? "偏低" : "正常 / 未标记异常"}</span><small>参考：{item.reference_text || (item.reference_low != null || item.reference_high != null ? `${item.reference_low ?? "—"}—${item.reference_high ?? "—"} ${item.unit || ""}` : "报告未提供")} · {item.sample_date || "日期未记录"}</small></div>)}</div> : <EmptyAnalyticsState title="尚未导入已确认的体检指标" text="导入健康资料并确认指标后，这里才会显示真实数值。" action={<button className="report-secondary" onClick={() => go("家庭健康")}>上传健康资料</button>} />}</section><section className="report-panel"><div className="report-panel-head"><div><h2>健康指标趋势</h2><p>同项指标的真实时间序列</p></div></div><HealthMetricTrendChart metrics={data.metrics} /></section></div>
      <div className="report-two-col"><section className="report-panel"><div className="report-panel-head"><div><h2>食物结构雷达</h2><p>餐次覆盖率与多样性</p></div></div><NutritionRadar structure={data.structure} /></section><section className="report-panel"><div className="report-panel-head"><div><h2>菜品组成</h2><p>来自当前对象的方案</p></div></div><FoodStructureChart structure={data.structure} /></section></div>
      <section className="report-panel"><div className="report-panel-head"><div><h2>膳食计划与执行跟踪</h2><p>记录已完成、调整或未执行的餐次，成为报告依据</p></div>{subjectId === "self" && <button onClick={() => go("膳食计划")}>生成方案 <ArrowRight size={15} /></button>}</div>{data.current_plan ? <div className="report-meal-list">{sortMeals(data.current_plan.meals || []).map((meal) => { const execution = data.execution.find((item) => item.meal_id === meal.id); return <article key={meal.id}><div><time>{meal.date} · {meal.meal_type}</time><b>{meal.structure?.recipes?.map((item) => item.name).join("、") || meal.menu?.map((item: any) => item.name).join("、") || `${meal.recipe_ids.length} 道菜`}</b><small>状态：{execution?.status === "DONE" ? "已完成" : execution?.status === "SKIPPED" ? "未执行" : execution?.status === "ADJUSTED" ? "已调整" : "未记录"}</small></div><div className="report-execution-controls"><input aria-label={`${meal.date}${meal.meal_type}执行备注`} placeholder="可填写执行反馈" value={feedback[meal.id] || ""} onChange={(event) => setFeedback((current) => ({ ...current, [meal.id]: event.target.value }))} /><button disabled={busy} onClick={() => void record(data.current_plan!.id, meal.id, "DONE")}>已完成</button><button disabled={busy} onClick={() => void record(data.current_plan!.id, meal.id, "ADJUSTED")}>已调整</button><button disabled={busy} onClick={() => void record(data.current_plan!.id, meal.id, "SKIPPED")}>未执行</button></div></article>; })}</div> : <EmptyAnalyticsState title={subjectId === "self" ? "还没有可分析的膳食方案" : "该成员尚未关联个人计划"} text={subjectId === "self" ? "可在膳食计划页生成并保存方案，随后追踪每餐执行。" : "账户本人的方案不会自动归属给家庭成员；该成员的报告仍可展示档案和已确认指标。"} />}</section>
      <section className="report-panel"><div className="report-panel-head"><div><h2>膳食安排趋势</h2><p>逐日餐次与蔬菜、蛋白类覆盖</p></div></div><DietTrendChart structure={data.structure} /></section>
      <p className="report-data-note">{data.data_note}</p>
    </>}
  </div>;
}
