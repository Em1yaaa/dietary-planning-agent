import { useEffect, useState } from "react";
import { ArrowDown, ArrowUp, CalendarDays, ChartNoAxesColumn, ChevronLeft, ChevronRight, House, MessagesSquare, Search, X } from "lucide-react";
import { api } from "../services/api";
import "./admin-dashboard.css";

type RankOrder = "total" | "average";
type RankedHousehold = { username: string; rank: number | null; score: number | null; member_count: number; average_score: number | null; rank_change: number | null };
type Ranking = { as_of: string; items: RankedHousehold[] };
type DayCount = { date: string; count: number };
type Dashboard = {
  planning_today: number;
  conversations_today: number;
  recipes_total: number;
  recommendation_trend: DayCount[];
  recipe_time_distribution: { name: string; value: number }[];
  popular_recipes: { recipe_id: string; name: string; count: number }[];
};

const number = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 1 });
const bands = [
  { lower: 0, upper: 100, label: "100 分以下" },
  { lower: 100, upper: 200, label: "100–199 分" },
  { lower: 200, upper: 300, label: "200–299 分" },
  { lower: 300, upper: 400, label: "300–399 分" },
  { lower: 400, upper: Infinity, label: "400 分及以上" },
];
const pageSize = 10;
const inBand = (score: number | null, band: typeof bands[number]) =>
  score !== null && score >= band.lower && score < band.upper;

function useDashboardData<T>(path: string) {
  const [revision, setRevision] = useState(0);
  const [result, setResult] = useState<{ key: string; data?: T; error?: string }>();
  const key = path + "|" + revision;
  useEffect(() => {
    const controller = new AbortController();
    api<T>(path, { signal: controller.signal }).then(
      data => { if (!controller.signal.aborted) setResult({ key, data }); },
      reason => { if (!controller.signal.aborted) setResult({ key, error: reason instanceof Error ? reason.message : "数据读取失败" }); },
    );
    return () => controller.abort();
  }, [key, path]);
  return { ...(result?.key === key ? result : {}), previousData: result?.data, retry: () => setRevision(current => current + 1) };
}

function DashboardStatus({ error, retry }: { error?: string; retry: () => void }) {
  return <div className="dash-status" role={error ? "alert" : "status"}>
    {error ? <>{error} <button onClick={retry}>重新加载</button></> : "正在读取数据…"}
  </div>;
}

function HouseholdRanking({ ranking, order, setOrder, updating }: { ranking: Ranking; order: RankOrder; setOrder: (order: RankOrder) => void; updating: boolean }) {
  const [query, setQuery] = useState("");
  const [range, setRange] = useState<number | null>(null);
  const [size, setSize] = useState("");
  const [page, setPage] = useState(1);
  const normalized = query.trim().toLowerCase();
  const filtered = ranking.items.filter(item =>
    item.username.toLowerCase().includes(normalized) && (size === "" || item.member_count === Number(size)) &&
    (range === null || inBand(item.score, bands[range]))
  );
  const pages = Math.max(1, Math.ceil(filtered.length / pageSize));
  const currentPage = Math.min(page, pages);
  const start = (currentPage - 1) * pageSize;
  const scores = ranking.items.flatMap(item => item.score === null ? [] : [item.score]);
  const maximum = Math.max(1, ...scores);
  const distribution = bands.map(band => scores.filter(score => inBand(score, band)).length);
  const sizes = [...new Set(ranking.items.map(item => item.member_count))].sort((a,b) => a-b);
  const clear = () => { setQuery(""); setSize(""); setRange(null); setPage(1); };
  return <>
    <section className="product-card dash-panel dash-ranking" aria-labelledby="ranking-title" aria-busy={updating}>
      <div className="dash-panel-title">
        <div><h2 id="ranking-title">家庭总分排行榜</h2><p>按{order === "total" ? "家庭总分" : "人均分"}排名，同分并列。名次变化按当前家庭成员与七天前比较。</p></div>
        <span className="dash-count" role="status">{updating ? "更新排行中…" : `${scores.length} 户已计分`}</span>
      </div>
      <div className="dash-filter">
        <label className="dash-search"><Search aria-hidden="true"/><input type="search" aria-label="搜索排行账号" placeholder="搜索家庭账号" value={query} onChange={e => { setQuery(e.target.value); setPage(1); }}/></label>
        <select aria-label="按家庭人数筛选" value={size} onChange={e => { setSize(e.target.value); setPage(1); }}><option value="">全部人数</option>{sizes.map(n => <option key={n} value={n}>{n} 人家庭</option>)}</select>
        <select aria-label="排行排序方式" value={order} onChange={e => { setOrder(e.target.value as RankOrder); setPage(1); }}><option value="total">总分排序</option><option value="average">人均分排序</option></select>
        {range !== null && <button className="dash-range-tag" onClick={() => { setRange(null); setPage(1); }} aria-label={`清除分段筛选：${bands[range].label}`}>{bands[range].label}<X aria-hidden="true"/></button>}
      </div>
      <table className="dash-ranking-table">
        <thead><tr><th scope="col">名次</th><th scope="col">家庭账号</th><th scope="col">人数</th><th scope="col">人均分</th><th scope="col">较上周</th><th scope="col">总分</th></tr></thead>
        <tbody>{filtered.slice(start, start + pageSize).map(item =>
          <tr key={item.username} data-place={item.rank}>
            <td><span className="dash-place">{item.rank ?? "—"}</span></td>
            <th scope="row">{item.username}</th>
            <td>{item.member_count}</td>
            <td>{item.average_score?.toFixed(1) ?? "—"}</td>
            <td>{item.rank_change == null ? "—" : item.rank_change === 0 ? <span className="rank-steady">持平</span> :
              <span className={item.rank_change > 0 ? "rank-up" : "rank-down"} aria-label={`${item.rank_change > 0 ? "上升" : "下降"}${Math.abs(item.rank_change)}名`}>
                {item.rank_change > 0 ? <ArrowUp aria-hidden="true"/> : <ArrowDown aria-hidden="true"/>}{Math.abs(item.rank_change)}
              </span>}</td>
            <td><span className="dash-score">{item.score !== null && <span className="dash-meter" aria-hidden="true"><i style={{width: `${item.score / maximum * 100}%`}}/></span>}<strong>{item.score === null ? "待计分" : number.format(item.score)}</strong></span></td>
          </tr>
        )}</tbody>
      </table>
      {filtered.length === 0 && <div className="dash-status">{ranking.items.length ? <>没有符合条件的账号。<button onClick={clear}>清除筛选</button></> : "暂无家庭账号"}</div>}
      <footer className="dash-pages">
        <span role="status">{filtered.length ? `第 ${start + 1}–${Math.min(start + pageSize, filtered.length)} 个，共 ${filtered.length} 个` : "共 0 个"}</span>
        <nav aria-label="排行榜分页">
          <button aria-label="排行榜上一页" onClick={() => setPage(currentPage - 1)} disabled={currentPage <= 1}><ChevronLeft aria-hidden="true"/></button>
          <span>{currentPage} / {pages}</span>
          <button aria-label="排行榜下一页" onClick={() => setPage(currentPage + 1)} disabled={currentPage >= pages}><ChevronRight aria-hidden="true"/></button>
        </nav>
      </footer>
    </section>
    <section className="product-card dash-panel dash-distribution" aria-labelledby="dist-title">
      <div className="dash-panel-title"><div><h2 id="dist-title">家庭总分分布</h2><p>点选分段可筛选排行。</p></div><span>{scores.length} 户已计分</span></div>
      <div className="dash-bands">{bands.map((band, index) =>
        <button key={band.label} aria-pressed={range === index} aria-label={`${band.label}，${distribution[index]} 户`}
          onClick={() => { setRange(range === index ? null : index); setPage(1); }}>
          <span>{band.label}</span><i aria-hidden="true"><b style={{width: `${distribution[index] / Math.max(1, scores.length) * 100}%`}}/></i><strong>{distribution[index]} 户</strong>
        </button>
      )}</div>
    </section>
  </>;
}

function PlanningTrend({ values }: { values: DayCount[] }) {
  const total = values.reduce((sum, row) => sum + row.count, 0);
  const peak = Math.max(0, ...values.map(row => row.count));
  const scale = Math.ceil(Math.max(2, peak) / 2) * 2;
  const points = values.map((row, index) => `${index / Math.max(1, values.length - 1) * 1000},${100 - row.count / scale * 100}`);
  if (!values.length) return <p className="dash-status">该时段暂无规划记录</p>;
  return <div className="dash-trend">
    <div className="dash-trend-summary"><strong>{number.format(total)} <small>次规划</small></strong><span>单日峰值 {number.format(peak)} 次</span></div>
    <div className="dash-plot" role="img" aria-label={`规划请求趋势，共 ${total} 次，单日峰值 ${peak} 次`}>
      <div className="dash-y-axis" aria-hidden="true"><span>{scale}</span><span>{scale / 2}</span><span>0</span></div>
      <svg viewBox="0 0 1000 100" preserveAspectRatio="none" aria-hidden="true">
        <defs><linearGradient id="dash-trend-fill" x1="0" x2="0" y1="0" y2="1"><stop stopColor="#338568" stopOpacity=".28"/><stop offset="1" stopColor="#338568" stopOpacity=".03"/></linearGradient></defs>
        <path className="dash-plot-grid" d="M0 0H1000 M0 50H1000 M0 100H1000" />
        <polygon points={`0,100 ${points.join(" ")} 1000,100`} fill="url(#dash-trend-fill)"/>
        <polyline points={points.join(" ")} fill="none" stroke="#207458" strokeWidth="3" vectorEffect="non-scaling-stroke" strokeLinejoin="round"/>
      </svg>
    </div>
    <div className="dash-x-axis" aria-hidden="true"><span>{values[0].date.slice(5)}</span><span>{values[Math.floor(values.length / 2)].date.slice(5)}</span><span>{values[values.length - 1].date.slice(5)}</span></div>
    <details className="dash-day-details"><summary>查看逐日数据</summary><dl>{values.map(row =>
      <div key={row.date}><dt>{row.date}</dt><dd>{row.count} 次</dd></div>
    )}</dl></details>
  </div>;
}

function RecipeTimes({ items, total }: { items: Dashboard["recipe_time_distribution"]; total: number }) {
  return <section className="product-card dash-panel dash-times" aria-labelledby="times-title">
    <div className="dash-panel-title"><div><h2 id="times-title">菜谱预计用时</h2><p>全库 {number.format(total)} 道菜谱</p></div></div>
    {total ? <>
      <div className="dash-time-strip" aria-hidden="true">{items.map((item,i) => <i key={item.name} className={`band-${i}`} style={{flexGrow:item.value}}/>)}</div>
      <dl className="dash-time-legend">{items.map((item,i) => <div key={item.name}><dt><i className={`band-${i}`} aria-hidden="true"/>{item.name}</dt><dd>{number.format(item.value)} 道</dd></div>)}</dl>
    </> : <p className="dash-status">菜谱库暂无数据</p>}
  </section>;
}

export function AdminDashboardPage() {
  const [days, setDays] = useState(7);
  const [order, setOrder] = useState<RankOrder>("total");
  const ranking = useDashboardData<Ranking>(`/api/v1/admin/family-rankings?sort_by=${order}`);
  const visibleRanking = ranking.data ?? ranking.previousData;
  const activity = useDashboardData<Dashboard>(`/api/v1/admin/dashboard?days=${days}`);
  const scores = visibleRanking?.items.flatMap(row => row.score === null ? [] : [row.score]) || [];
  const mean = scores.length ? scores.reduce((sum,value) => sum + value, 0) / scores.length : null;
  const figures = [
    { label:"已计分家庭", value:visibleRanking ? scores.length : null, unit:"户", icon:House },
    { label:"平均家庭总分", value:mean, unit:"分", icon:ChartNoAxesColumn },
    { label:"今日规划请求", value:activity.data?.planning_today, unit:"次", icon:CalendarDays },
    { label:"今日对话提问", value:activity.data?.conversations_today, unit:"条", icon:MessagesSquare },
  ];
  return <div className="product-page admin-page admin-overview">
    <header className="page-intro"><div><h1>仪表盘</h1><p>家庭总分与膳食服务使用情况</p></div>
      {visibleRanking && <span className="dash-date"><CalendarDays aria-hidden="true"/><time dateTime={visibleRanking.as_of}>{visibleRanking.as_of}</time></span>}
    </header>
    <div className="admin-stat-grid dash-figures">{figures.map(({label,value,unit,icon:Icon}) =>
      <article className="product-card" key={label}><span><Icon aria-hidden="true"/>{label}</span><strong>{value == null ? "—" : number.format(value)}{value != null && <small>{unit}</small>}</strong></article>
    )}</div>
    <div className="dash-households">
      {visibleRanking ? <HouseholdRanking ranking={visibleRanking} order={order} setOrder={setOrder} updating={!ranking.data}/> : <section className="product-card dash-panel dash-ranking"><h2>家庭总分排行榜</h2><DashboardStatus {...ranking}/></section>}
      {activity.data ? <RecipeTimes items={activity.data.recipe_time_distribution} total={activity.data.recipes_total}/> : <section className="product-card dash-panel dash-times"><h2>菜谱预计用时</h2><DashboardStatus {...activity}/></section>}
    </div>
    <div className="dash-activity-head"><h2>服务使用情况</h2><div className="period-switch" role="group" aria-label="服务使用统计时段">{[7,30].map(n =>
      <button key={n} className={days === n ? "active" : ""} aria-pressed={days === n} onClick={() => setDays(n)}>近 {n} 天</button>
    )}</div></div>
    {activity.data ? <div className="dash-service">
      <section className="product-card dash-panel"><div className="dash-panel-title"><h2>规划请求趋势</h2></div><PlanningTrend values={activity.data.recommendation_trend}/></section>
      <section className="product-card dash-panel"><div className="dash-panel-title"><div><h2>热门菜谱</h2><p>按时段内推荐和点击次数合计，展示前五道。</p></div></div>
        {activity.data.popular_recipes.length ? <ol className="dash-popular">{activity.data.popular_recipes.slice(0,5).map((row,index) =>
          <li key={row.recipe_id}><span>{index+1}</span><b>{row.name}</b><strong>{number.format(row.count)} 次</strong></li>
        )}</ol> : <p className="dash-status">这段时间暂无菜谱推荐或点击记录。</p>}
      </section>
    </div> : <DashboardStatus {...activity}/>}
  </div>;
}
