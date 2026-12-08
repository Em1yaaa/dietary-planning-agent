import { useEffect, useRef, useState } from "react";
import { ArrowLeft, Clock3, Download, RefreshCw } from "lucide-react";
import { api } from "../services/api";
import { DietTrendChart, FoodStructureChart, HealthMetricTrendChart, NutritionRadar } from "./Charts";
import { downloadReportPdf } from "./downloadReportPdf";
import { formatDateTime, reportNames, sortMeals } from "./types";
import type { PersonalData, Report, ScoreDay } from "./types";

const join = (items: string[] | undefined) => items?.filter(Boolean).join("、") || "未记录";

function ScoreTrend({days}: {days:ScoreDay[]}) {
  if(!days.length)return null;
  const sorted=[...days].sort((left,right)=>left.date.localeCompare(right.date));
  const first=sorted[0], last=sorted[sorted.length-1];
  const change=last.score-first.score;
  const height=80;
  const low=Math.max(0,5*Math.floor((Math.min(...sorted.map(d=>d.score))-2)/5));
  const high=Math.min(100,5*Math.ceil((Math.max(...sorted.map(d=>d.score))+2)/5));
  const x=(i:number)=>8+i*344/Math.max(1,sorted.length-1);
  const y=(score:number)=>8+(high-score)/Math.max(1,high-low)*(height-16);
  return <div className="document-score"><div><span>健康得分</span><b>{last.score}<small> / 100</small></b>
    <small>{first.date===last.date?"本期得分":change===0?"与期初持平":(change>0?"较期初上升 ":"较期初下降 ")+Math.abs(change)+" 分"}</small></div>
    <figure><svg viewBox="0 0 360 80" preserveAspectRatio="none" role="img" aria-label={"健康得分从"+first.score+"分到"+last.score+"分"}>
      {[8,40,72].map(k=><line key={k} x1="8" y1={k} x2="352" y2={k} stroke="#cedfd1" strokeDasharray="3 4"/>)}
      <polyline points={sorted.map((d,i)=>[x(i),y(d.score)].join(",")).join(" ")} fill="none" stroke="#176451" strokeWidth="2.5" vectorEffect="non-scaling-stroke"/>
      {sorted.map((d,i)=><circle key={d.date} cx={x(i)} cy={y(d.score)} r={i===sorted.length-1?3:2} fill="#176451"><title>{d.date} · {d.score} 分</title></circle>)}
    </svg><figcaption><span>{first.date}</span><span>{last.date}</span></figcaption></figure>
  </div>;
}

function ProfileFacts({profile}: {profile:PersonalData["profile"]}) {
  const facts = [
    ["年龄", profile.age == null ? null : profile.age+" 岁"],["性别",profile.sex],
    ["身高",profile.height_cm == null ? null : profile.height_cm+" cm"],["体重",profile.weight_kg == null ? null : profile.weight_kg+" kg"],
    ["BMI",profile.bmi],["活动强度",profile.activity_level],["健康目标",join(profile.goals)],["健康状况",join(profile.health_status)],
    ["过敏食材",join(profile.allergies)],["饮食忌口",join(profile.dislikes)],
    ["饮食偏好",profile.preferences?.length ? join(profile.preferences) : null],
  ].filter(([,value])=>value!=null && value!=="");
  return <dl className="document-facts">{facts.map(([label,value])=><div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
    {Object.entries(profile.reported_metrics || {}).map(([label,value])=><div key={label}><dt>档案记录 · {label}</dt><dd>{value}</dd></div>)}
  </dl>;
}

function ConfirmedMetrics({metrics}: {metrics:PersonalData["metrics"]}) {
  if(!metrics.length)return null;
  const flags:Record<string,string>={HIGH:"偏高",LOW:"偏低",NORMAL:"正常"};
  return <div className="document-metrics"><h3>已确认体检指标</h3><div className="document-table-wrap"><table>
    <thead><tr><th>指标</th><th>记录值</th><th>参考范围</th><th>日期</th></tr></thead>
    <tbody>{metrics.map((m,i)=><tr key={[m.metric_code,m.sample_date,i].join("-")}><th scope="row">{m.metric_name || m.metric_code}</th>
      <td>{m.value_numeric ?? "未记录"} {m.unit || ""}{flags[m.abnormal_flag] && <small>{" · "+flags[m.abnormal_flag]}</small>}</td>
      <td>{m.reference_text || (m.reference_low!=null || m.reference_high!=null ? (m.reference_low ?? "—")+" 至 "+(m.reference_high ?? "—") : "未记录")}</td>
      <td>{m.sample_date || "未记录"}</td></tr>)}</tbody></table></div></div>;
}

function FocusItems({items}: {items:PersonalData["focus"]}) {
  if(!items.length)return null;
  return <div className="report-document-issues">{items.map(item=><div key={item.title}><b>{item.title}</b><p>{item.suggestion}</p><small>{item.basis}</small></div>)}</div>;
}

export function ReportDetailPage({report,onBack,onUpdated}: {report:Report;onBack:()=>void;onUpdated:(report:Report)=>void}) {
  const [busy,setBusy] = useState<"download"|"generate"|null>(null);
  const [error,setError] = useState("");
  const inFlight = useRef(false);
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(()=>{heading.current?.focus({preventScroll:true});},[report.report_id]);
  const family = report.report_type==="HOUSEHOLD" ? report.snapshot_data : null;
  const person = report.report_type!=="HOUSEHOLD" ? report.snapshot_data : null;
  const data = report.snapshot_data;
  const meals = sortMeals(data.meals ?? person?.current_plan?.meals ?? []);
  async function action(kind:"download"|"generate") {
    if(inFlight.current)return;
    inFlight.current=true;setBusy(kind);setError("");
    try {
      if(kind==="download") await downloadReportPdf(report);
      else onUpdated(await api<Report>("/api/v1/nutrition-reports/"+encodeURIComponent(report.report_id)+"/regenerate",{method:"POST"}));
    } catch(reason){setError(reason instanceof Error ? reason.message : "报告操作失败");}
    finally {inFlight.current=false;setBusy(null);}
  }
  return <div className="product-page reporting-page report-document-page">
    <div className="report-document-toolbar"><button className="report-back" disabled={!!busy} onClick={onBack}><ArrowLeft size={17}/>返回报告中心</button><div>
      <button className="report-secondary" disabled={!!busy} onClick={()=>void action("generate")}><RefreshCw size={16}/>{busy==="generate"?"正在生成新版…":"生成新版"}</button>
      <button className="report-primary compact" disabled={!!busy} onClick={()=>void action("download")}><Download size={17}/>{busy==="download"?"正在准备 PDF…":"下载 PDF"}</button>
    </div></div>
    {error && <p className="report-inline-error" role="alert">{error}</p>}
    <article className="report-document">
      <header className="report-document-cover"><span>方太膳食智研</span><h1 ref={heading} tabIndex={-1}>{reportNames[report.report_type]}</h1>
        <p>{family?.household.name || person?.profile.display_name || report.subject_name}{person?.profile.relationship && " · "+person.profile.relationship}</p>
        <div><span><Clock3 size={15}/>{formatDateTime(report.generated_at)}</span><span>第 {report.version} 版</span></div></header>
      <section className="document-block"><h2>{family?"家庭健康概况":"身体与健康档案"}</h2>
        {data.score_history && <ScoreTrend days={data.score_history}/>}
        {family && <><dl className="document-facts"><div><dt>家庭成员</dt><dd>{family.members.length} 位</dd></div><div><dt>家庭共餐</dt><dd>{data.structure.meal_count} 餐</dd></div>
          <div><dt>需关注的体检指标</dt><dd>{family.attention_count} 项</dd></div><div><dt>成员健康目标</dt><dd>{join(family.goals)}</dd></div>
          <div><dt>家庭过敏食材</dt><dd>{join(family.allergies)}</dd></div></dl>
          {family.members.length>0 && <h3>成员身体与饮食档案</h3>}
          <div className="document-roster">{family.members.map(member=><details key={member.id}><summary><b>{member.profile.display_name}</b>
            <span>{member.profile.relationship}{member.profile.age!=null && " · "+member.profile.age+" 岁"}</span>
            {member.score_history?.length ? <small>健康分 {member.score_history.at(-1)?.score}</small> : null}</summary>
            <ProfileFacts profile={member.profile}/><ConfirmedMetrics metrics={member.metrics}/><FocusItems items={member.focus}/>
          </details>)}</div>
        </>}
        {person && <><ProfileFacts profile={person.profile}/><ConfirmedMetrics metrics={person.metrics}/>
          {person.metrics.some((m,i)=>m.value_numeric!=null && m.sample_date && person.metrics.slice(0,i).some(other=>other.metric_code===m.metric_code && other.value_numeric!=null && other.sample_date)) &&
            <HealthMetricTrendChart metrics={person.metrics}/>}
          <FocusItems items={person.focus}/></>}
      </section>
      <section className="document-block"><h2>膳食结构</h2><p>{data.structure.summary}</p>
        {data.structure.meal_count>0 && <><div className="report-document-charts"><NutritionRadar structure={data.structure}/><FoodStructureChart structure={data.structure}/></div>
          <p className="report-data-note">{data.structure.reference}</p></>}
        {data.structure.issues.length>0 && <div className="report-document-issues">{data.structure.issues.map(item=><div key={item.title}><b>{item.title}</b><p>{item.evidence}</p><small>{item.suggestion}</small></div>)}</div>}
      </section>
      <section className="document-block"><h2>{report.report_type==="PERSONAL"?"配餐与执行记录":report.report_type==="MEMBER"?"成员参与的共餐":"家庭共餐记录"}</h2>
        {report.report_type==="PERSONAL" && person && <p>已保存 {person.plans.length} 份方案，记录 {person.execution_summary.recorded} 餐执行情况。其中完成 {person.execution_summary.completed} 餐、调整 {person.execution_summary.adjusted} 餐、未执行 {person.execution_summary.skipped} 餐。</p>}
        {meals.length>0 ? <div className="report-document-meals">{meals.map(meal=><div key={meal.id}><b>{meal.date} · {meal.meal_type}</b>
          <span>{meal.menu?.map(d=>d.name).join("、") || meal.structure?.recipes.map(d=>d.name).join("、") || meal.recipe_ids.length+" 道菜"}</span></div>)}</div>
          : <p>当前报告范围还没有餐次记录。</p>}
        {data.structure.daily_trend?.length>1 && <DietTrendChart structure={data.structure}/>}
      </section>
      <footer className="report-document-footer"><b>报告数据来源</b><p>{data.data_note}</p><small>报告编号 {report.report_id} · 数据版本 {report.source_version}</small></footer>
    </article>
  </div>;
}
