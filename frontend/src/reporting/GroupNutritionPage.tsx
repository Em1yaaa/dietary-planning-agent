import { useEffect, useState } from "react";
import { ArrowLeft, ArrowRight, Building2, Download, FileText, Pencil, Plus, Search, Sparkles, Trash2, Upload } from "lucide-react";
import { api } from "../services/api";
import { BreakdownChart, DietTrendChart, EmptyAnalyticsState, FoodStructureChart, NutritionRadar } from "./Charts";
import type { GroupData, GroupProfile, Report } from "./types";
import { sortMeals } from "./types";

type RecipeHit = { recipe_id: string; name: string; nutrition_roles?: string[] };
type PlanOption = { id: string; title: string };
type GeneratedResult = { saved_meals: number; skipped_existing: number };
const isoToday = () => new Date().toLocaleDateString("sv-SE");
const latestWeek = (meals: GroupData["meals"]) => {
  const sorted = sortMeals(meals);
  if (!sorted.length) return { meals: sorted, label: "最近录入周的餐次与菜品" };
  const monday = new Date(`${sorted[sorted.length - 1].date}T00:00:00`);
  monday.setDate(monday.getDate() - (monday.getDay() + 6) % 7);
  const sunday = new Date(monday);
  sunday.setDate(sunday.getDate() + 6);
  const start = monday.toLocaleDateString("sv-SE");
  const end = sunday.toLocaleDateString("sv-SE");
  return { meals: sorted.filter((meal) => meal.date >= start && meal.date <= end), label: `${start} 至 ${end}` };
};

export function GroupNutritionPage({ onBack, onCreated }: { onBack: () => void; onCreated: (report: Report) => void }) {
  const [groups, setGroups] = useState<GroupProfile[]>([]);
  const [groupId, setGroupId] = useState("");
  const [data, setData] = useState<GroupData | null>(null);
  const [plans, setPlans] = useState<PlanOption[]>([]);
  const [name, setName] = useState("");
  const [creating, setCreating] = useState(false);
  const [editingGroup, setEditingGroup] = useState(false);
  const [groupType, setGroupType] = useState("学校");
  const [peopleCount, setPeopleCount] = useState(30);
  const [ageGroup, setAgeGroup] = useState("");
  const [requirements, setRequirements] = useState("");
  const [mealTypes, setMealTypes] = useState(["早餐", "午餐", "晚餐"]);
  const [mealDate, setMealDate] = useState(isoToday());
  const [mealType, setMealType] = useState("午餐");
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<RecipeHit[]>([]);
  const [selected, setSelected] = useState<RecipeHit[]>([]);
  const [editingMealId, setEditingMealId] = useState("");
  const [generationStartDate, setGenerationStartDate] = useState(isoToday());
  const [generationDays, setGenerationDays] = useState(3);
  const [generationQuery, setGenerationQuery] = useState("家常营养均衡，适合团体供餐");
  const [replaceExisting, setReplaceExisting] = useState(false);
  const [planId, setPlanId] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const refreshGroups = (preferredId?: string) => api<GroupProfile[]>("/api/v1/groups").then((items) => {
    setGroups(items);
    const nextId = items.find((item) => item.id === preferredId)?.id || items.find((item) => item.id === groupId)?.id || items[0]?.id || "";
    setGroupId(nextId);
    return nextId;
  });
  const refreshData = (id = groupId) => id ? api<GroupData>(`/api/v1/groups/${id}`).then((value) => { setData(value); setMealType((current) => value.group.meal_types.includes(current) ? current : value.group.meal_types[0] || "午餐"); }) : Promise.resolve(setData(null));
  useEffect(() => { void refreshGroups().catch((reason) => setError(String(reason))); api<PlanOption[]>("/api/v1/plans").then(setPlans).catch(() => setPlans([])); }, []);
  useEffect(() => { void refreshData().catch((reason) => setError(String(reason))); }, [groupId]);
  useEffect(() => { if (!query.trim()) { setResults([]); return; } const timer = window.setTimeout(() => { api<{ items: RecipeHit[] }>(`/api/v1/recipes?q=${encodeURIComponent(query.trim())}&limit=12`).then((response) => setResults(response.items)).catch(() => setResults([])); }, 250); return () => window.clearTimeout(timer); }, [query]);
  const run = async (task: () => Promise<unknown>, message: string | ((result: unknown) => string)) => { setBusy(true); setError(""); setNotice(""); try { const result = await task(); const nextId = await refreshGroups(typeof result === "string" ? result : undefined); await refreshData(nextId); setNotice(typeof message === "function" ? message(result) : message); } catch (reason) { setError(reason instanceof Error ? reason.message : "操作失败"); } finally { setBusy(false); } };
  const openCreate = () => { setName(""); setGroupType("学校"); setPeopleCount(30); setAgeGroup(""); setRequirements(""); setMealTypes(["早餐", "午餐", "晚餐"]); setEditingGroup(false); setCreating(true); };
  const openEdit = () => { if (!data) return; setName(data.group.name); setGroupType(data.group.group_type); setPeopleCount(data.group.people_count); setAgeGroup(data.group.age_group || ""); setRequirements(data.group.special_requirements.join("、")); setMealTypes(data.group.meal_types); setCreating(false); setEditingGroup(true); };
  const saveGroup = () => void run(async () => { const group = await api<GroupProfile>(editingGroup ? `/api/v1/groups/${groupId}` : "/api/v1/groups", { method: editingGroup ? "PUT" : "POST", body: JSON.stringify({ name: name.trim(), group_type: groupType, people_count: peopleCount, age_group: ageGroup || null, special_requirements: requirements.split(/[、,，]/).map((part) => part.trim()).filter(Boolean), meal_types: mealTypes }) }); setName(""); setCreating(false); setEditingGroup(false); return group.id; }, editingGroup ? "团体档案已更新" : "团体档案已建立");
  const removeGroup = () => { if (!data || !window.confirm(`确认删除“${data.group.name}”及其 ${data.meals.length} 条食谱吗？此操作无法撤销；已生成的报告快照仍保留。`)) return; void run(async () => { await api(`/api/v1/groups/${groupId}`, { method: "DELETE" }); setCreating(false); setEditingGroup(false); setEditingMealId(""); setSelected([]); return ""; }, "团体档案及其食谱已删除"); };
  const saveMeal = () => { if (!groupId || !selected.length) return; void run(async () => { await api(`/api/v1/groups/${groupId}/meals${editingMealId ? `/${editingMealId}` : ""}`, { method: "PUT", body: JSON.stringify({ date: mealDate, meal_type: mealType, recipe_ids: selected.map((item) => item.recipe_id) }) }); setSelected([]); setEditingMealId(""); }, editingMealId ? "餐次修改已保存，图表已更新" : "餐次已保存，图表已更新"); };
  const generateMeals = () => { if (!groupId) return; void run(() => api<GeneratedResult>(`/api/v1/groups/${groupId}/generate-meals`, { method: "POST", body: JSON.stringify({ start_date: generationStartDate, days: generationDays, query: generationQuery.trim(), replace_existing: replaceExisting }) }), (result) => { const value = result as GeneratedResult; return `已生成 ${value.saved_meals} 餐${value.skipped_existing ? `，跳过 ${value.skipped_existing} 个已录入餐次` : ""}；可在下方逐餐调整。`; }); };
  const importPlan = () => { if (!groupId || !planId) return; void run(() => api(`/api/v1/groups/${groupId}/import-plan`, { method: "POST", body: JSON.stringify({ plan_id: planId }) }), "已将方案餐次导入团体食谱"); };
  const importCsv = async (file: File | undefined) => { if (!file || !groupId) return; const csv_text = await file.text(); void run(() => api(`/api/v1/groups/${groupId}/import-csv`, { method: "POST", body: JSON.stringify({ csv_text }) }), "CSV 食谱已导入"); };
  const removeMeal = (mealId: string) => {
    if (!window.confirm("确认删除这条团体餐次吗？已生成的旧版报告不会改变。")) return;
    void run(() => api(`/api/v1/groups/${groupId}/meals/${mealId}`, { method: "DELETE" }), "餐次已移除");
  };
  const editMeal = (meal: GroupData["meals"][number]) => {
    setEditingMealId(meal.id);
    setMealDate(meal.date);
    setMealType(meal.meal_type);
    setSelected((meal.structure?.recipes || []).map((recipe) => ({ recipe_id: recipe.id, name: recipe.name })));
    document.getElementById("group-meal-editor")?.scrollIntoView({ behavior: "smooth", block: "center" });
  };
  const generate = async () => { if (!groupId) return; setBusy(true); setError(""); try { onCreated(await api<Report>("/api/v1/nutrition-reports", { method: "POST", body: JSON.stringify({ report_type: "GROUP", subject_id: groupId }) })); } catch (reason) { setError(reason instanceof Error ? reason.message : "报告生成失败"); } finally { setBusy(false); } };
  const exportCsv = () => { if (!data) return; const rows = [["日期", "餐次", "菜品", "主食/蛋白/蔬菜覆盖", "数据来源"], ...sortMeals(data.meals).map((meal) => [meal.date, meal.meal_type, meal.structure?.recipes.map((item) => item.name).join("、") || "", meal.structure?.roles.join("、") || "", "已录入菜谱"] )]; const text = "\ufeff" + rows.map((row) => row.map((cell) => `"${String(cell).replaceAll('"', '""')}"`).join(",")).join("\r\n"); const link = document.createElement("a"); link.href = URL.createObjectURL(new Blob([text], { type: "text/csv;charset=utf-8" })); link.download = `${data.group.name}-食谱报表.csv`; link.click(); window.setTimeout(() => URL.revokeObjectURL(link.href), 1000); };
  const week = latestWeek(data?.meals || []);
  return <div className="product-page reporting-page">
    <button className="report-back" onClick={onBack}><ArrowLeft size={17} /> 报告中心</button>
    <header className="report-hero"><div><span className="report-eyebrow">团体膳食版</span><h1>团体膳食，从录入到交付。</h1><p>面向学校、幼儿园与机构，所有分析均来自当前团体的真实食谱。</p></div>{data && <button className="report-primary" onClick={() => void generate()} disabled={busy || !data.structure.meal_count} title={!data.structure.meal_count ? "先录入至少一餐食谱" : undefined}><FileText size={17} /> 生成团体报告</button>}</header>
    <div className="report-stage-line">{["团体建档", "食谱录入", "结构配平", "审核确认", "报表导出"].map((item, index) => <div key={item}><span>{index + 1}</span>{item}</div>)}</div>
    {error && <p className="report-inline-error" role="alert">{error}</p>}{notice && <p className="report-inline-success" role="status">{notice}</p>}
    <section className="report-panel report-group-profile">
      <div className="report-panel-head"><div><h2>团体档案</h2><p>人数表示供餐规模，不推算人均营养摄入</p></div>{groups.length > 0 ? <button onClick={creating ? () => setCreating(false) : openCreate}><Plus size={15} /> {creating ? "收起建档" : "新建团体"}</button> : <Building2 />}</div>
      {groups.length > 0 && <div className="report-group-actions"><label className="report-select-line">当前团体 <select value={groupId} onChange={(event) => { setGroupId(event.target.value); setCreating(false); setEditingGroup(false); setEditingMealId(""); setSelected([]); }}>{groups.map((item) => <option key={item.id} value={item.id}>{item.name} · {item.people_count} 人</option>)}</select></label><button className="report-secondary compact" type="button" onClick={openEdit} disabled={busy}><Pencil size={15} /> 编辑档案</button><button className="report-danger" type="button" onClick={removeGroup} disabled={busy}><Trash2 size={15} /> 删除团体</button></div>}
      {data && <div className="report-group-identity"><strong>{data.group.name}</strong><span>{data.group.group_type} · {data.group.people_count} 人{data.group.age_group ? ` · ${data.group.age_group}` : ""}</span><span>已录入 {data.structure.meal_count} 餐{data.period ? ` · ${data.period.start} 至 ${data.period.end}` : ""}</span><small>特殊要求：{data.group.special_requirements.join("、") || "未记录"}</small></div>}
      {(creating || editingGroup || !groups.length) && <><h3 className="report-form-title">{editingGroup ? "编辑当前团体" : "建立团体档案"}</h3><div className="report-form-grid"><label>团体名称 <input value={name} onChange={(event) => setName(event.target.value)} placeholder="如：阳光幼儿园" /></label><label>团体类型 <select value={groupType} onChange={(event) => setGroupType(event.target.value)}><option>学校</option><option>幼儿园</option><option>养老机构</option><option>企事业单位</option><option>其他</option></select></label><label>就餐人数 <input type="number" min={1} max={100000} value={peopleCount} onChange={(event) => setPeopleCount(Number(event.target.value))} /></label><label>年龄段 <input value={ageGroup} onChange={(event) => setAgeGroup(event.target.value)} placeholder="如：3—6 岁" /></label><label className="wide">特殊需求 <input value={requirements} onChange={(event) => setRequirements(event.target.value)} placeholder="如：少盐、无坚果；用逗号分隔" /></label></div><fieldset className="report-meal-types"><legend>供餐餐次</legend>{["早餐", "早点", "午餐", "午点", "晚餐", "夜宵"].map((item) => <label key={item}><input type="checkbox" checked={mealTypes.includes(item)} onChange={(event) => setMealTypes((current) => event.target.checked ? [...current, item] : current.filter((value) => value !== item))} />{item}</label>)}</fieldset><div className="report-form-actions"><button className="report-primary compact" disabled={busy || !name.trim() || peopleCount < 1 || !mealTypes.length} onClick={saveGroup}>{editingGroup ? <Pencil size={16} /> : <Plus size={16} />} {editingGroup ? "保存档案修改" : "建立团体档案"}</button>{(creating || editingGroup) && <button className="report-secondary compact" onClick={() => { setCreating(false); setEditingGroup(false); }}>取消</button>}</div></>}
    </section>
    {data ? <>
      <div className="report-group-overview">
        <section className="report-panel report-group-week"><div className="report-panel-head"><div><h2>周食谱速览</h2><p>{week.label}</p></div><button onClick={exportCsv} disabled={!data.meals.length}><Download size={15} /> 导出全部 CSV</button></div>{week.meals.length ? <div className="report-group-week-list">{week.meals.map((meal) => <div key={meal.id}><b>{meal.date} · {meal.meal_type}</b><span>{meal.structure?.recipes.map((item) => item.name).join("、") || "菜谱待识别"}</span></div>)}</div> : <EmptyAnalyticsState title="尚无周食谱" text="录入一餐后，这里会立即显示可核查的菜品。" />}</section>
        <section className="report-panel"><div className="report-panel-head"><div><h2>整组食物结构</h2><p>主食、蛋白类与蔬菜覆盖</p></div></div><NutritionRadar structure={data.structure} /></section>
        <section className="report-panel"><div className="report-panel-head"><div><h2>结构检查与配平</h2><p>问题来自已录入食谱</p></div></div>{data.structure.issues.length ? <div className="report-focus-list">{data.structure.issues.slice(0, 3).map((item) => <article key={item.title}><b>{item.title}</b><p>{item.evidence}</p><small>{item.suggestion}</small></article>)}</div> : data.structure.meal_count ? <p className="report-data-note">已录入餐次未发现主食、蛋白类、蔬菜结构缺口或菜品重复；不等于营养素达标。</p> : <EmptyAnalyticsState title="先录入食谱" text="录入后会生成可核查的结构问题与调整建议。" />}<button className="report-text-button" onClick={() => document.getElementById("group-meal-review")?.scrollIntoView({ behavior: "smooth", block: "start" })}>查看食谱并调整 <ArrowRight size={15} /></button></section>
      </div>
      <div className="report-metric-grid report-group-metrics"><article><Building2 /><span>供餐人数</span><b>{data.group.people_count} 人</b><small>{data.group.group_type}</small></article><article><FileText /><span>已录入餐次</span><b>{data.structure.meal_count} 餐</b><small>周期：{data.period ? `${data.period.start} 至 ${data.period.end}` : "尚未录入"}</small></article><article><FileText /><span>菜品重复率</span><b>{data.structure.dish_count ? `${(data.structure.repeat_rate * 100).toFixed(1)}%` : "—"}</b><small>重复出现次数 / 总菜品出现次数</small></article><article><FileText /><span>结构待调整</span><b>{data.structure.issues.length} 项</b><small>基于已录入餐次</small></article></div>
      <div className="report-two-col report-group-breakdowns"><section className="report-panel"><div className="report-panel-head"><div><h2>菜品类别分布</h2><p>每道菜只计入一个主要类别</p></div></div><FoodStructureChart structure={data.structure} /></section><section className="report-panel"><div className="report-panel-head"><div><h2>烹饪方式分布</h2><p>按菜谱标注的做法统计</p></div></div><BreakdownChart items={data.structure.method_counts} /></section></div>
      <div className="report-two-col report-group-details"><section className="report-panel"><div className="report-panel-head"><div><h2>食材类别</h2><p>按菜谱解析出的不同食材计数</p></div></div><BreakdownChart items={data.structure.ingredient_categories} unit="种食材" /></section><section className="report-panel"><div className="report-panel-head"><div><h2>蛋白来源</h2><p>按菜谱食材线索分类，一餐可有多类</p></div></div><BreakdownChart items={data.structure.protein_sources} /></section></div>
      <section className="report-panel report-group-trend"><div className="report-panel-head"><div><h2>供餐趋势</h2><p>按日展示餐次、蔬菜与蛋白类覆盖</p></div></div><DietTrendChart structure={data.structure} /></section>
      <section className="report-panel report-group-generator"><div className="report-panel-head"><div><h2>智能生成团体食谱</h2><p>按团体餐次与特殊需求生成，可在审核区逐餐修改；默认保留已录入餐次。</p></div><Sparkles size={20} aria-hidden="true" /></div>
        <div className="report-form-grid"><label>开始日期 <input type="date" value={generationStartDate} onChange={(event) => setGenerationStartDate(event.target.value)} /></label><label>生成天数 <select value={generationDays} onChange={(event) => setGenerationDays(Number(event.target.value))}><option value={1}>1 天</option><option value={3}>3 天</option><option value={7}>7 天</option></select></label><label className="wide">供餐需求 <input value={generationQuery} onChange={(event) => setGenerationQuery(event.target.value)} maxLength={500} placeholder="如：清淡家常、无坚果、适合幼儿园" /></label></div>
        <label className="report-replace-toggle"><input type="checkbox" checked={replaceExisting} onChange={(event) => setReplaceExisting(event.target.checked)} /> 覆盖同日期、同餐次的现有食谱</label>
        <button className="report-primary compact" disabled={busy || !generationStartDate} onClick={generateMeals}><Sparkles size={16} /> {busy ? "正在处理…" : "生成团体食谱"}</button><p className="report-data-note">生成依据为现有菜谱和团体档案中的需求；如涉及个人疾病或过敏，应先核对每位成员的适用性。</p>
      </section>
      <div className="report-two-col report-group-editor"><section className="report-panel" id="group-meal-editor"><div className="report-panel-head"><div><h2>{editingMealId ? "修改团体餐次" : "手动录入食谱"}</h2><p>搜索菜谱并加入指定日期与餐次；修改已生成食谱后会重新计算图表。</p></div>{editingMealId && <button onClick={() => { setEditingMealId(""); setSelected([]); }} type="button">取消修改</button>}</div><div className="report-form-grid"><label>日期 <input type="date" value={mealDate} onChange={(event) => setMealDate(event.target.value)} /></label><label>餐次 <select value={mealType} onChange={(event) => setMealType(event.target.value)}>{data.group.meal_types.map((item) => <option key={item}>{item}</option>)}</select></label></div><label className="report-search"><Search size={17} /><input aria-label="搜索菜谱" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="搜索菜名或食材" /></label>{results.length > 0 && <div className="report-search-results">{results.map((item) => <button key={item.recipe_id} onClick={() => setSelected((current) => current.some((recipe) => recipe.recipe_id === item.recipe_id) ? current : [...current, item])}><Plus size={14} />{item.name}</button>)}</div>}<div className="report-selected">{selected.map((item) => <button key={item.recipe_id} onClick={() => setSelected((current) => current.filter((recipe) => recipe.recipe_id !== item.recipe_id))}>{item.name} ×</button>)}</div><button className="report-primary compact" disabled={busy || !selected.length} onClick={saveMeal}>{editingMealId ? "保存餐次修改" : "保存该餐食谱"} <ArrowRight size={16} /></button></section>
      <section className="report-panel"><div className="report-panel-head"><div><h2>批量导入</h2><p>可从自己的方案或标准 CSV 批量录入</p></div></div><label className="report-select-line">已有方案 <select value={planId} onChange={(event) => setPlanId(event.target.value)}><option value="">选择已保存方案</option>{plans.map((item) => <option key={item.id} value={item.id}>{item.title}</option>)}</select></label><button className="report-secondary" disabled={busy || !planId} onClick={importPlan}><ArrowRight size={15} /> 导入方案餐次</button><div className="report-file-import"><Upload size={19} /><label>导入 CSV 食谱<input type="file" accept=".csv,text/csv" onChange={(event) => void importCsv(event.target.files?.[0])} /></label><small>列名：date,meal_type,recipes；菜名用 | 分隔</small></div></section></div>
      <section className="report-panel report-group-table" id="group-meal-review"><div className="report-panel-head"><div><h2>食谱审核与报表</h2><p>核对每餐内容后导出；修改会重新计算图表</p></div><button onClick={exportCsv}><Download size={16} /> 导出 CSV</button></div>{data.meals.length ? <div className="report-meal-list">{sortMeals(data.meals).map((meal) => <article key={meal.id}><div><time>{meal.date} · {meal.meal_type}{meal.source === "GENERATED" ? " · 智能生成" : ""}</time><b>{meal.structure?.recipes.map((item) => item.name).join("、") || "菜谱待识别"}</b><small>{meal.structure?.roles.join(" · ") || "食物类别待识别"}</small></div><div className="report-execution-controls"><button onClick={() => editMeal(meal)} disabled={busy}>调整此餐</button><button className="report-danger" onClick={() => removeMeal(meal.id)} disabled={busy} aria-label={`删除 ${meal.date} ${meal.meal_type}`}><Trash2 size={16} /> 删除</button></div></article>)}</div> : <EmptyAnalyticsState title="团体食谱还是空的" text="可智能生成、手动录入，或从方案 / CSV 批量导入。" />}</section>
      <p className="report-data-note report-group-note">{data.data_note}</p>
    </> : <section className="report-panel"><EmptyAnalyticsState title="先建立团体档案" text="建档后即可录入食谱、检查结构并生成可导出的团体报告。" /></section>}
    <button className="report-text-button report-group-back" onClick={onBack}><ArrowLeft size={16} /> 返回报告中心</button>
  </div>;
}
