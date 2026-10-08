import { useState } from "react";
import { ArrowLeft, Clock3, Printer, RefreshCw } from "lucide-react";
import { api } from "../services/api";
import { DietTrendChart, FoodStructureChart, HealthMetricTrendChart, NutritionRadar } from "./Charts";
import type { GroupData, PersonalData, Report } from "./types";
import { formatDateTime, sortMeals } from "./types";

export function ReportDetailPage({ report, onBack, onUpdated }: { report: Report; onBack: () => void; onUpdated: (report: Report) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const isPersonal = report.report_type === "PERSONAL";
  const personal = isPersonal ? report.snapshot_data as PersonalData : null;
  const group = isPersonal ? null : report.snapshot_data as GroupData;
  const data = report.snapshot_data;
  const title = isPersonal ? "个人健康营养报告" : "团体膳食分析报告";
  const regenerate = async () => { setBusy(true); setError(""); try { onUpdated(await api<Report>(`/api/v1/nutrition-reports/${report.report_id}/regenerate`, { method: "POST" })); } catch (reason) { setError(reason instanceof Error ? reason.message : "重新生成失败"); } finally { setBusy(false); } };
  return <div className="product-page reporting-page report-document-page">
    <div className="report-document-toolbar"><button className="report-back" onClick={onBack}><ArrowLeft size={17} /> 返回编辑</button><div><button className="report-secondary" disabled={busy} onClick={() => void regenerate()}><RefreshCw size={16} /> {busy ? "正在生成…" : "根据最新数据生成新版"}</button><button className="report-primary compact" onClick={() => window.print()}><Printer size={16} /> 打印 / 导出 PDF</button></div></div>
    {error && <p className="report-inline-error" role="alert">{error}</p>}
    <article className="report-document">
      <header className="report-document-cover"><span>方太膳食智研 · 健康营养报告</span><h1>{title}</h1><p>{personal?.profile.display_name || group?.group.name || "未命名对象"}</p><div><span><Clock3 size={15} /> 生成于 {formatDateTime(report.generated_at)}</span><span>第 {report.version} 版</span></div></header>
      <section className="report-document-section"><div className="report-section-number">01</div><div>
        <h2>{isPersonal ? "健康档案与目标" : "团体基本信息"}</h2>
        {personal ? <div className="report-document-facts">
          <p><b>对象</b>{personal.profile.display_name} · {personal.profile.relationship}</p>
          {personal.profile.age != null && <p><b>年龄</b>{personal.profile.age} 岁</p>}
          {personal.profile.sex && <p><b>性别</b>{personal.profile.sex}</p>}
          {personal.profile.height_cm != null && <p><b>身高</b>{personal.profile.height_cm} cm</p>}
          {personal.profile.weight_kg != null && <p><b>体重</b>{personal.profile.weight_kg} kg</p>}
          <p><b>目标</b>{personal.profile.goals?.join("、") || "未记录"}</p>
          <p><b>健康状态</b>{personal.profile.health_status?.join("、") || "未记录"}</p>
          <p><b>过敏与忌口</b>{[...(personal.profile.allergies || []), ...(personal.profile.dislikes || [])].join("、") || "未记录"}</p>
          {personal.profile.bmi != null && <p><b>BMI</b>{personal.profile.bmi}</p>}
          {Object.entries(personal.profile.reported_metrics || {}).map(([key, value]) => <p key={key}><b>原始体检 · {key}</b>{value}</p>)}
          {personal.metrics.map((item) => <p key={`${item.metric_code}-${item.sample_date || ""}`}><b>已确认 · {item.metric_name || item.metric_code}</b>{item.value_numeric ?? "数值缺失"} {item.unit || ""} · {item.abnormal_flag === "HIGH" ? "偏高" : item.abnormal_flag === "LOW" ? "偏低" : "正常"} · 参考 {item.reference_text || (item.reference_low != null || item.reference_high != null ? `${item.reference_low ?? "—"}—${item.reference_high ?? "—"}` : "未提供")} · {item.sample_date || "日期未记录"}</p>)}
        </div> : group && <div className="report-document-facts"><p><b>团体</b>{group.group.name} · {group.group.group_type}</p><p><b>供餐规模</b>{group.group.people_count} 人</p><p><b>年龄段</b>{group.group.age_group || "未记录"}</p><p><b>特殊需求</b>{group.group.special_requirements.join("、") || "未记录"}</p><p><b>餐次</b>{group.group.meal_types.join("、")}</p><p><b>已录入周期</b>{group.period ? `${group.period.start} 至 ${group.period.end}` : "未录入"}</p></div>}
        {personal && personal.metrics.length >= 2 && <HealthMetricTrendChart metrics={personal.metrics} />}
      </div></section>
      <section className="report-document-section"><div className="report-section-number">02</div><div><h2>膳食结构分析</h2><p>{data.structure.summary}</p><div className="report-document-charts"><NutritionRadar structure={data.structure} /><FoodStructureChart structure={data.structure} /></div>{group && <div className="report-document-facts"><p><b>菜品重复率</b>{(group.structure.repeat_rate * 100).toFixed(1)}%（重复出现次数 / 总出现次数）</p><p><b>烹饪方式</b>{group.structure.method_counts.map((item) => `${item.name} ${item.count} 道`).join("、") || "未识别"}</p><p><b>食材类别</b>{group.structure.ingredient_categories.map((item) => `${item.name} ${item.count} 种`).join("、") || "未识别"}</p><p><b>蛋白来源</b>{group.structure.protein_sources.map((item) => `${item.name} ${item.count} 道`).join("、") || "未识别"}</p></div>}<p className="report-data-note">{data.structure.reference || data.data_note}</p></div></section>
      <section className="report-document-section"><div className="report-section-number">03</div><div><h2>{isPersonal ? "配餐与执行" : "食谱录入与配平"}</h2>{personal ? <><p>已保存方案 {personal.plans.length} 份；已有执行记录 {personal.execution_summary.recorded} 餐，其中完成 {personal.execution_summary.completed} 餐、调整 {personal.execution_summary.adjusted} 餐、未执行 {personal.execution_summary.skipped} 餐。</p>{personal.current_plan ? <div className="report-document-meals">{sortMeals(personal.current_plan.meals || []).map((meal) => <div key={meal.id}><b>{meal.date} · {meal.meal_type}</b><span>{meal.menu?.map((item: any) => item.name).join("、") || `${meal.recipe_ids.length} 道菜`}</span></div>)}</div> : <p>该对象尚未关联膳食方案，因此不生成配餐结论。</p>}</> : group && <><p>共录入 {group.structure.meal_count} 餐、{group.structure.dish_count} 道菜。团体人数仅用于描述供餐规模，不参与营养摄入量推算。</p><div className="report-document-meals">{sortMeals(group.meals).map((meal) => <div key={meal.id}><b>{meal.date} · {meal.meal_type}</b><span>{meal.structure?.recipes.map((item) => item.name).join("、") || "菜谱待识别"}</span></div>)}</div></>}</div></section>
      <section className="report-document-section"><div className="report-section-number">04</div><div><h2>需关注的结构问题</h2>{data.structure.issues.length ? <div className="report-document-issues">{data.structure.issues.map((item) => <div key={item.title}><b>{item.title}</b><p>{item.evidence}</p><small>{item.suggestion}</small></div>)}</div> : <p>{data.structure.meal_count ? "已分析餐次未发现食物结构缺口或菜品重复；不等于完成医学营养评估。" : "无可分析餐次，暂不作结构判断。"}</p>}{personal?.focus.length ? <div className="report-document-issues">{personal.focus.map((item) => <div key={item.title}><b>{item.title}</b><p>{item.suggestion}</p><small>规则依据：{item.basis}</small></div>)}</div> : null}</div></section>
      <section className="report-document-section"><div className="report-section-number">05</div><div><h2>每日安排趋势</h2><DietTrendChart structure={data.structure} /></div></section>
      <footer className="report-document-footer"><b>数据口径与边界</b><p>{data.data_note}</p><p>本报告是生成时的数据快照；后续修改计划或档案不会改写这一版本。需要更新时，请生成新版。</p><small>来源版本：{report.source_version} · 报告编号：{report.report_id}</small></footer>
    </article>
  </div>;
}
