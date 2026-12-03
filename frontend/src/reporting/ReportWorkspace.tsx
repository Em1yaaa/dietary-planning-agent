import { useEffect, useRef, useState } from "react";
import { ArrowRight, BookUser, ChartNoAxesCombined, Check, ChevronRight, CircleUserRound, ClipboardList, FileText, House } from "lucide-react";
import { api } from "../services/api";
import { PlanExecution } from "./PersonalNutritionPage";
import { ReportDetailPage } from "./ReportDetailPage";
import { formatDateTime, reportNames } from "./types";
import type { Household, HouseholdData, PersonalData, Report, ReportScope, ReportSummary, Subject } from "./types";

const scopes = [
  {type:"PERSONAL", title:"个人", description:"我的身体档案与膳食计划", icon:CircleUserRound},
  {type:"HOUSEHOLD", title:"整个家庭", description:"全家健康情况与共餐安排", icon:House},
  {type:"MEMBER", title:"家庭成员", description:"一位成员的身体与饮食记录", icon:BookUser},
] as const;
type Source = { type:"HOUSEHOLD"; value:HouseholdData } | { type:"PERSONAL" | "MEMBER"; value:PersonalData };

function SourcePreview({scope, subjectId, busy, generate, go}: {
  scope:ReportScope; subjectId:string; busy:boolean; generate:()=>void; go:(page:string)=>void;
}) {
  const [source,setSource] = useState<Source | null>(null);
  const [error,setError] = useState("");
  const [revision,setRevision] = useState(0);
  useEffect(()=>{
    let current = true;
    setError("");
    async function load() {
      try {
        const id = encodeURIComponent(subjectId);
        const result: Source = scope === "HOUSEHOLD"
          ? {type:scope, value:await api<HouseholdData>("/api/v1/analytics/households/"+id)}
          : {type:scope, value:await api<PersonalData>("/api/v1/analytics/personal/"+id)};
        if (current) setSource(result);
      } catch(reason) { if(current) setError(reason instanceof Error ? reason.message : "资料加载失败"); }
    }
    void load();
    return ()=>{current=false;};
  },[scope,subjectId,revision]);
  if(error) return <p className="report-inline-error" role="alert">{error} <button className="report-text-button" onClick={()=>setRevision(r=>r+1)}>重试</button></p>;
  if(!source) return <p className="report-loading" role="status">正在读取报告对象的资料…</p>;
  const family = source.type==="HOUSEHOLD" ? source.value : null;
  const person = source.type!=="HOUSEHOLD" ? source.value : null;
  const facts = family ? [
    [family.members.length,"家庭成员","位"],
    [family.members.reduce((n,m)=>n+m.metrics.length,0),"已确认体检指标","项"],
    [family.structure.meal_count,"家庭共餐","餐"],
  ] : [
    [person!.profile.goals.length,"健康目标","项"],
    [person!.metrics.length + Object.keys(person!.profile.reported_metrics || {}).length,"已录入体检指标","项"],
    [person!.structure.meal_count,scope==="MEMBER"?"参与共餐":"计划餐次","餐"],
  ];
  return <>
    <div className="report-preflight">
      <div className="report-preflight-head"><div><span>本次报告对象</span><h3>{family?.household.name || person?.profile.display_name}</h3></div>
        <button className="report-primary" disabled={busy} onClick={generate}><FileText size={17}/>{busy?"正在生成…":"生成"+reportNames[scope]}</button></div>
      <dl className="report-source-facts">{facts.map(([value,label,unit])=><div key={label}><dt>{label}</dt><dd>{value}<small>{unit}</small></dd></div>)}</dl>
      {family && family.members.length>0 && <p className="report-roster">报告成员 · {family.members.map(m=>m.profile.display_name).join("、")}</p>}
      {family && !family.members.length && <p>当前家庭还未添加成员。<button className="report-text-button" onClick={()=>go("家庭健康")}>添加家庭成员</button></p>}
      {!source.value.structure.meal_count && <p className="report-source-note">{scope==="PERSONAL"?"尚无个人计划餐次，本次报告将汇总已有健康档案。":"当前范围还没有共餐记录，本次报告将汇总已有成员档案。"}</p>}
    </div>
    {source.type==="PERSONAL" && <PlanExecution data={source.value} onSaved={()=>setRevision(r=>r+1)}/>}
  </>;
}

export function NutritionReportPage({go}: {go:(page:string)=>void}) {
  const [scope,setScope] = useState<ReportScope>("PERSONAL");
  const [households,setHouseholds] = useState<Household[]>([]);
  const [members,setMembers] = useState<Subject[]>([]);
  const [householdId,setHouseholdId] = useState("");
  const [memberId,setMemberId] = useState("");
  const [optionsReady,setOptionsReady] = useState(false);
  const [optionsError,setOptionsError] = useState("");
  const [optionsRevision,setOptionsRevision] = useState(0);
  const [report,setReport] = useState<Report | null>(null);
  const [reports,setReports] = useState<ReportSummary[] | null>(null);
  const [historyRevision,setHistoryRevision] = useState(0);
  const [historyError,setHistoryError] = useState("");
  const [actionError,setActionError] = useState("");
  const [historyAction,setHistoryAction] = useState(false);
  const [busy,setBusy] = useState(false);
  const inFlight = useRef(false);
  const returnFocus = useRef("");
  useEffect(()=>{
    if (!report && returnFocus.current) {
      document.getElementById(returnFocus.current)?.focus();
      returnFocus.current="";
    }
  },[report]);
  useEffect(()=>{
    let current=true; setOptionsError("");setOptionsReady(false);
    Promise.all([api<Household[]>("/api/v1/households"), api<Subject[]>("/api/v1/analytics/subjects")])
      .then(([families,subjects])=>{
        if(!current)return;
        const people=subjects.filter(item=>item.kind==="MEMBER");
        setHouseholds(families);setMembers(people);setHouseholdId(families[0]?.id || "");setMemberId(people[0]?.id || "");
        setOptionsReady(true);
      }).catch(reason=>{if(current)setOptionsError(reason.message);});
    return ()=>{current=false;};
  },[optionsRevision]);
  useEffect(()=>{
    let current=true;
    setHistoryError("");
    api<ReportSummary[]>("/api/v1/nutrition-reports")
      .then(items=>{if(current)setReports(items);})
      .catch(reason=>{if(current)setHistoryError(reason.message);});
    return ()=>{current=false;};
  },[historyRevision]);
  const subjectId = scope==="PERSONAL"?"self":scope==="HOUSEHOLD"?householdId:memberId;
  const open = async (existingId?:string) => {
    if(inFlight.current || (!existingId && !subjectId))return;
    inFlight.current=true;setBusy(true);setActionError("");setHistoryAction(!!existingId);
    try {
      const result = existingId
        ? await api<Report>("/api/v1/nutrition-reports/"+encodeURIComponent(existingId))
        : await api<Report>("/api/v1/nutrition-reports",{method:"POST",body:JSON.stringify({report_type:scope,subject_id:subjectId})});
      returnFocus.current=existingId ? "history-"+existingId : "scope-"+scope;
      setReport(result);window.scrollTo({top:0});
      if(!existingId)setHistoryRevision(r=>r+1);
    } catch(reason){setActionError(reason instanceof Error ? reason.message : "报告打开失败");}
    finally { inFlight.current=false;setBusy(false); }
  };
  if(report) return <ReportDetailPage key={report.report_id} report={report} onBack={()=>{setReport(null);window.scrollTo({top:0});}}
    onUpdated={next=>{setReport(next);setHistoryRevision(r=>r+1);window.scrollTo({top:0});}}/>;
  return <div className="product-page reporting-page">
    <header className="report-hero report-center-header"><div><h1>营养报告</h1><p>为自己、全家或一位家人整理身体状况、体检指标和膳食记录，保存为 PDF。</p></div><ClipboardList aria-hidden="true"/></header>
    <section className="report-panel"><div className="report-panel-head"><h2>选择报告范围</h2></div>
      <div className="report-scope-choices" role="group" aria-label="报告范围">{scopes.map(({type,title,description,icon:Icon})=>
        <button key={type} id={"scope-"+type} className={scope===type?"selected":""} aria-pressed={scope===type} disabled={busy}
          onClick={()=>{setScope(type);setActionError("");}}><Icon aria-hidden="true"/><span><b>{title}</b><small>{description}</small></span>{scope===type && <Check size={17} className="scope-check" aria-hidden="true"/>}</button>)}</div>
      {scope!=="PERSONAL" && optionsError && <p className="report-inline-error" role="alert">{optionsError} <button className="report-text-button" onClick={()=>setOptionsRevision(r=>r+1)}>重新读取家庭档案</button></p>}
      {scope!=="PERSONAL" && !optionsError && !optionsReady && <p className="report-loading">正在读取家庭档案…</p>}
      {scope==="HOUSEHOLD" && optionsReady && households.length>0 && <label className="report-person-picker">家庭<select aria-label="报告家庭" value={householdId} disabled={busy} onChange={e=>{setHouseholdId(e.target.value);setActionError("");}}>{households.map(f=><option key={f.id} value={f.id}>{f.name}</option>)}</select></label>}
      {scope==="MEMBER" && optionsReady && members.length>0 && <label className="report-person-picker">家庭成员<select aria-label="报告成员" value={memberId} disabled={busy} onChange={e=>{setMemberId(e.target.value);setActionError("");}}>{members.map(m=><option key={m.id} value={m.id}>{m.display_name} · {m.relationship}{households.length>1 && m.household_name ? " · "+m.household_name : ""}</option>)}</select></label>}
      {!subjectId && optionsReady && <div className="report-no-subject"><House aria-hidden="true"/><p>{scope==="HOUSEHOLD"?"先建立家庭，就能生成全家的营养报告。":"先添加一位家庭成员，就能查看该成员的营养报告。"}</p><button className="report-secondary" onClick={()=>go("家庭健康")}>前往家庭健康 <ArrowRight size={15}/></button></div>}
      {subjectId && <SourcePreview key={scope+subjectId} scope={scope} subjectId={subjectId} busy={busy} go={go} generate={()=>void open()}/>}
      {actionError && !historyAction && <p className="report-inline-error" role="alert">{actionError}</p>}
    </section>
    <section className="report-panel"><div className="report-panel-head"><div><h2>历史报告</h2><p>按生成时间排列，可查看并下载已保存的版本。</p></div><ChartNoAxesCombined aria-hidden="true"/></div>
      {actionError && historyAction && <p className="report-inline-error" role="alert">{actionError}</p>}
      {historyError ? <p className="report-inline-error" role="alert">{historyError} <button className="report-text-button" onClick={()=>setHistoryRevision(r=>r+1)}>重试</button></p>
        : reports===null ? <p role="status">正在读取历史报告…</p>
        : reports.length ? <div className="report-history">{reports.map(item=><button key={item.report_id} id={"history-"+item.report_id} disabled={busy} onClick={()=>void open(item.report_id)}>
          <span className="report-history-icon"><FileText/></span><span><b>{item.subject_name || scopes.find(s=>s.type===item.report_type)?.title} · {reportNames[item.report_type]}</b><small>{formatDateTime(item.generated_at)} · 第 {item.version} 版</small></span><ChevronRight/></button>)}</div>
        : <p className="report-empty-history">第一份报告生成后会保存在这里。</p>}
    </section>
  </div>;
}
