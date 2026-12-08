import { useState } from "react";
import { api } from "../services/api";
import type { Execution, PersonalData } from "./types";
import { sortMeals } from "./types";

const states = { PENDING: "待执行", DONE: "已完成", ADJUSTED: "已调整", SKIPPED: "未执行" };

export function PlanExecution({data, onSaved}: { data: PersonalData; onSaved: () => void }) {
  const [saving, setSaving] = useState("");
  const [notes, setNotes] = useState<Record<string,string>>({});
  const [message, setMessage] = useState("");
  const plan = data.current_plan;
  if (!plan?.meals?.length) return null;
  async function record(mealId: string, status: Execution["status"], previousNote: string | null) {
    if (!plan || saving) return;
    setSaving(mealId);
    setMessage("");
    try {
      await api("/api/v1/plan-executions", {method:"POST", body:JSON.stringify({
        plan_id: plan.id, meal_id: mealId, status, feedback: notes[mealId] ?? previousNote,
      })});
      onSaved();
      setMessage("已保存本餐的执行记录");
    } catch (reason) {
      setMessage(reason instanceof Error ? reason.message : "执行记录保存失败");
    } finally { setSaving(""); }
  }
  return <details className="report-execution-panel report-panel">
    <summary>记录每餐执行情况 <span>{plan.title}</span></summary>
    {message && <p role="status">{message}</p>}
    <div className="report-meal-list">{sortMeals(plan.meals).map(meal=>{
      const entry = data.execution.find(item=>item.meal_id===meal.id);
      return <article key={meal.id}><div><time>{meal.date} · {meal.meal_type}</time>
        <b>{meal.structure?.recipes?.map(r=>r.name).join("、") || meal.menu?.map(r=>r.name).join("、")}</b>
        <small>{entry ? states[entry.status] : "未记录"}</small></div>
        <div className="report-execution-controls"><input aria-label={meal.date+meal.meal_type+"执行备注"} placeholder="执行备注（可选）"
          value={notes[meal.id] ?? entry?.feedback ?? ""} onChange={e=>setNotes({...notes,[meal.id]:e.target.value})}/>
          {(["DONE","ADJUSTED","SKIPPED"] as const).map(status=><button key={status} disabled={!!saving} aria-pressed={entry?.status===status}
            onClick={()=>void record(meal.id,status,entry?.feedback || null)}>{states[status]}</button>)}
        </div></article>;
    })}</div>
  </details>;
}
