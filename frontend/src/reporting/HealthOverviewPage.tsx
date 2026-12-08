import { useEffect, useState } from "react";
import { ArrowRight, CalendarDays, ClipboardCheck, HeartPulse, UsersRound } from "lucide-react";
import { api } from "../services/api";
import { DietTrendChart, EmptyAnalyticsState, FoodStructureChart, NutritionRadar } from "./Charts";
import type { OverviewData } from "./types";
import { mealOrder } from "./types";

function memberEmoji(member: { display_name: string; relationship: string; age?: number | null }) {
  const rel = member.relationship || "";
  const name = member.display_name || "";
  if ((member.age != null && member.age < 18) || /儿子|女儿|孩子|宝宝/.test(rel)) {
    return /女儿/.test(rel) ? "👧" : "🧒";
  }
  if ((member.age != null && member.age >= 60) || /祖|爷爷|奶奶|外公|外婆/.test(rel + name)) {
    return /奶奶|外婆/.test(rel + name) ? "👵" : "👴";
  }
  if (/母亲|妈妈|母/.test(rel + name)) return "👩";
  if (/父亲|爸爸|父/.test(rel + name)) return "👨";
  return "🙂";
}

export function HealthOverviewPage({ go }: { go: (page: string) => void }) {
  const [data, setData] = useState<OverviewData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let active = true;
    setLoading(true);
    setError("");
    api<OverviewData>("/api/v1/analytics/overview")
      .then((value) => active && setData(value))
      .catch((reason) => active && setError(reason instanceof Error ? reason.message : "数据加载失败"))
      .finally(() => active && setLoading(false));
    return () => { active = false; };
  }, [attempt]);
  if (loading) return <div className="report-loading" role="status">正在读取健康与膳食数据…</div>;
  if (error || !data) return <div className="report-error" role="alert">健康概览暂时无法显示：{error || "无可用数据"} <button className="report-text-button" onClick={() => setAttempt(n => n + 1)}>重新加载</button></div>;
  const profile = data.profile;
  const today = [...data.today_meals].sort((a, b) => (mealOrder[a.meal_type] ?? 9) - (mealOrder[b.meal_type] ?? 9));
  return <div className="product-page reporting-page">
    <header className="report-hero">
      <div><span className="report-eyebrow">健康概览</span><h1>看清今天，安排下一餐。</h1><p>依据你的档案与已保存方案，呈现真实的饮食结构和执行记录。</p></div>
      <button className="report-primary" onClick={() => go("单人规划")}>开始安排一餐 <ArrowRight size={18} /></button>
    </header>
    <div className="report-metric-grid">
      <article><HeartPulse /><span>健康关注</span><b>{[...(profile.health_status || []), ...(profile.goals || [])].length} 项</b><small>{[...(profile.health_status || []), ...(profile.goals || [])].slice(0, 2).join("、") || "暂无记录"}</small></article>
      <article><CalendarDays /><span>已分析餐次</span><b>{data.structure.meal_count} 餐</b><small>来自已保存的膳食计划</small></article>
      <article><ClipboardCheck /><span>执行记录</span><b>{data.execution_summary.recorded} 餐</b><small>其中完成 {data.execution_summary.completed} 餐</small></article>
      <article><UsersRound /><span>家庭成员</span><b>{data.family_members.length} 位</b><small>已纳入家庭档案</small></article>
    </div>
    <div className="report-two-col overview-top">
      <section className="report-panel">
        <div className="report-panel-head"><div><h2>今天的三餐</h2><p>按早、中、晚排列，以当前方案为准</p></div><button onClick={() => go("膳食计划")}>查看计划 <ArrowRight size={15} /></button></div>
        {today.length ? <div className="overview-meals">{["早餐", "午餐", "晚餐"].map((mealType) => { const meal = today.find((item) => item.meal_type === mealType); return <button key={mealType} onClick={() => go("膳食计划")}><span>{mealType}</span><b>{meal?.structure?.recipes?.map((recipe) => recipe.name).join("、") || "尚未安排"}</b><small>{meal?.structure?.roles?.join(" · ") || "可前往膳食计划安排"}</small>{meal?.structure?.recipes?.some((recipe) => recipe.minutes != null) && <em>{meal.structure.recipes.filter((recipe) => recipe.minutes != null).map((recipe) => `${recipe.name} ${recipe.minutes} 分钟`).join(" · ")}</em>}<ArrowRight size={15} /></button>; })}</div> : <EmptyAnalyticsState title="今天还没有安排餐次" text="可先创建三日或七日计划，今日餐次会自动出现在这里。" action={<button className="report-text-button" onClick={() => go("膳食计划")}>创建膳食计划 <ArrowRight size={15} /></button>} />}
      </section>
      <section className="report-panel"><div className="report-panel-head"><div><h2>膳食结构</h2><p>来自最近保存的方案</p></div></div><NutritionRadar structure={data.structure} /></section>
    </div>
    <div className="report-two-col">
      <section className="report-panel"><div className="report-panel-head"><div><h2>食物组成</h2><p>按菜谱类别统计菜品数</p></div></div><FoodStructureChart structure={data.structure} /></section>
      <section className="report-panel"><div className="report-panel-head"><div><h2>每日安排趋势</h2><p>展示录入餐次与食物覆盖</p></div></div><DietTrendChart structure={data.structure} simulate /></section>
    </div>
    <div className="report-two-col">
      <section className="report-panel"><div className="report-panel-head"><div><h2>家庭成员</h2><p>关注每个人不同的需要</p></div><button onClick={() => go("家庭健康")}>管理档案 <ArrowRight size={15} /></button></div>{data.family_members.length ? <div className="report-member-list">{data.family_members.map((member) => <div key={member.id}><span aria-hidden="true">{memberEmoji(member)}</span><div><b>{member.display_name} · {member.relationship}</b><small>目标：{member.goals?.join("、") || "未记录"}{member.attention_count ? ` · ${member.attention_count} 项体检关注` : ""}</small><small>过敏：{member.allergies?.join("、") || "未记录"}</small></div></div>)}</div> : <EmptyAnalyticsState title="尚无家庭成员" text="建立家庭档案后，可为成员单独查看营养报告。" />}</section>
      <section className="report-panel"><div className="report-panel-head"><div><h2>最近活动</h2><p>方案、执行与报告记录</p></div><button onClick={() => go("营养报告")}>进入报告中心 <ArrowRight size={15} /></button></div>{data.recent_activity.length ? <div className="report-activity">{data.recent_activity.map((item, index) => <div key={`${item.at}-${index}`}><i /><span>{item.text}</span><time>{new Date(item.at).toLocaleDateString("zh-CN")}</time></div>)}</div> : <EmptyAnalyticsState title="还没有活动记录" text="保存方案或生成报告后，记录会出现在这里。" />}</section>
    </div>
    <p className="report-data-note">{data.data_note}</p>
  </div>;
}
