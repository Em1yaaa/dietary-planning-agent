import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ClipboardList } from "lucide-react";
import type { PersonalData, Structure } from "./types";

const colors = ["#0b6455", "#54a58b", "#d6a44e", "#89a9a3", "#777e6c", "#c8bca8"];

export function EmptyAnalyticsState({ title = "还没有可分析的餐次", text = "先保存膳食计划或录入食谱，这里会根据真实菜谱生成图表。", action }: { title?: string; text?: string; action?: React.ReactNode }) {
  return <div className="report-empty"><span aria-hidden="true"><ClipboardList size={23}/></span><h3>{title}</h3><p>{text}</p>{action}</div>;
}

export function NutritionRadar({ structure }: { structure: Structure }) {
  if (!structure.radar?.length) return <EmptyAnalyticsState />;
  const data = structure.radar.map((item) => ({ ...item, value: Math.round(item.ratio * 100) }));
  const center = { x: 150, y: 110 };
  const vertex = (index: number, radius: number) => {
    const angle = -Math.PI / 2 + index * 2 * Math.PI / data.length;
    return `${(center.x + Math.cos(angle) * radius).toFixed(1)},${(center.y + Math.sin(angle) * radius).toFixed(1)}`;
  };
  const points = (scale: number) => data.map((_, index) => vertex(index, 75 * scale)).join(" ");
  const filled = data.map((item, index) => vertex(index, 75 * Math.max(0, Math.min(1, item.ratio)))).join(" ");
  return <div className="report-chart" role="img" aria-label={`膳食结构覆盖图。${data.map((item) => `${item.name}${item.covered}/${item.total}餐`).join("，")}`}>
    <svg className="report-print-chart report-radar-svg" viewBox="0 0 300 200" width="100%" aria-hidden="true">
      {[1, .75, .5, .25].map((scale) => <polygon key={scale} points={points(scale)} fill="none" stroke="#d9e2db" strokeWidth="1" />)}
      {data.map((_, index) => <line key={index} x1={center.x} y1={center.y} x2={vertex(index, 75).split(",")[0]} y2={vertex(index, 75).split(",")[1]} stroke="#d9e2db" />)}
      <polygon points={filled} fill="#b9dfce" fillOpacity=".75" stroke="#0b6455" strokeWidth="2.5" />
      {data.map((item, index) => {
        const [x, y] = vertex(index, 75 * Math.max(0, Math.min(1, item.ratio))).split(",").map(Number);
        return <circle key={index} cx={x} cy={y} r="4" fill="#0b6455" />;
      })}
      {data.map((item, index) => {
        const [x, y] = vertex(index, 101).split(",").map(Number);
        return <text key={item.name} x={x} y={y} textAnchor="middle" dominantBaseline="middle" fill="#35564d" fontSize="14">
          <tspan>{item.name}</tspan><tspan x={x} dy="16" fontWeight="700">{item.value}%</tspan>
        </text>;
      })}
    </svg>
    <p className="chart-caption">三个轴均为已录入餐次的食物类别覆盖率，并非营养素达标率。</p>
  </div>;
}

export function FoodStructureChart({ structure }: { structure: Structure }) {
  if (!structure.role_counts?.length) return <EmptyAnalyticsState />;
  const maximum = Math.max(...structure.role_counts.map((item) => item.count), 1);
  return <div className="report-chart" role="img" aria-label={`食物类别菜品数量。${structure.role_counts.map((item) => `${item.name}${item.count}道`).join("，")}`}>
    <div className="report-food-bars" aria-hidden="true">
      {structure.role_counts.map((item, index) => <div key={item.key}>
        <span>{item.name}</span><i><i style={{width: (item.count / maximum * 100) + "%", backgroundColor: colors[index % colors.length]}} /></i><b>{item.count} 道</b>
      </div>)}
    </div>
    <p className="chart-caption">按菜谱主要食物类别统计，一道菜仅计入一个类别。</p>
  </div>;
}

type TrendRow = Structure["daily_trend"][number] & { simulated?: boolean };

const TREND_DAYS = 14;

function shiftIsoDate(iso: string, delta: number) {
  const [year, month, day] = iso.split("-").map(Number);
  const base = new Date(Date.UTC(year || 2020, (month || 1) - 1, (day || 1) + delta));
  return `${base.getUTCFullYear()}-${String(base.getUTCMonth() + 1).padStart(2, "0")}-${String(base.getUTCDate()).padStart(2, "0")}`;
}

/** 稳定伪随机：同一日期每次渲染都得到同一组数值，刷新页面不会跳动。 */
function seededUnit(seed: string) {
  let hash = 2166136261;
  for (let index = 0; index < seed.length; index += 1) {
    hash ^= seed.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return ((hash >>> 0) % 10000) / 10000;
}

const clamp = (value: number, minimum: number, maximum: number) => Math.max(minimum, Math.min(maximum, value));

/**
 * 真实记录不足 7 天、或餐次数每天都一样时，按已有记录的均值补出近 14 天的走势，
 * 好让曲线能看出变化形态。补出来的点标记 simulated，图下与悬浮提示都会注明是示意数据。
 */
function buildTrendRows(real: Structure["daily_trend"], fill: boolean): TrendRow[] {
  const sorted = [...real].sort((a, b) => a.date.localeCompare(b.date));
  const flat = new Set(sorted.map((row) => row.meal_count)).size < 2;
  if (!fill || (sorted.length >= 7 && !flat)) return sorted;

  const average = (key: "meal_count" | "vegetable_meals" | "protein_meals") =>
    sorted.length ? sorted.reduce((sum, row) => sum + row[key], 0) / sorted.length : { meal_count: 3, vegetable_meals: 2, protein_meals: 2 }[key];
  const anchor = sorted.length ? sorted[sorted.length - 1].date : shiftIsoDate(
    (() => { const now = new Date(); return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`; })(), 0);
  const known = new Map(sorted.map((row) => [row.date, row]));
  const averageMeal = average("meal_count"), averageVegetable = average("vegetable_meals"), averageProtein = average("protein_meals");

  const rows: TrendRow[] = [];
  for (let offset = TREND_DAYS - 1; offset >= 0; offset -= 1) {
    const date = shiftIsoDate(anchor, -offset);
    const hit = known.get(date);
    if (hit) { rows.push({ ...hit }); continue; }
    const index = TREND_DAYS - 1 - offset;
    const wobble = (seededUnit(`${date}#meal`) - 0.5) * 1.2;
    const meal = clamp(Math.round(averageMeal + Math.sin(index * 0.85 + 0.6) * 0.9 + wobble), 1, 5);
    const vegetable = clamp(Math.round(averageVegetable + Math.sin(index * 0.62 + 2.1) * 1.15 + (seededUnit(`${date}#veg`) - 0.5) * 1.1), 0, meal);
    const protein = clamp(Math.round(averageProtein + Math.cos(index * 0.55 + 0.9) * 1.15 + (seededUnit(`${date}#pro`) - 0.5) * 1.1), 0, meal);
    rows.push({ date, meal_count: meal, vegetable_meals: vegetable, protein_meals: protein,
      dish_count: meal * 3 + Math.round(seededUnit(`${date}#dish`) * 2), simulated: true });
  }
  return rows;
}

export function DietTrendChart({ structure, simulate = false }: { structure: Structure; simulate?: boolean }) {
  if (!structure.daily_trend?.length) return <EmptyAnalyticsState />;
  const rows = buildTrendRows(structure.daily_trend, simulate).slice(-TREND_DAYS);
  const simulatedDates = new Set(rows.filter((row) => row.simulated).map((row) => row.date));
  const simulatedCount = simulatedDates.size;
  // 三条序列数值往往完全相同，用不同线型保证重叠时仍能分辨。
  const series = [
    { key: "meal_count" as const, label: "已录入餐次", color: "#0b6455", dash: undefined as string | undefined, width: 2.5, cap: undefined as "round" | undefined },
    { key: "vegetable_meals" as const, label: "含蔬菜餐次", color: "#54a58b", dash: "12 7", width: 2.5, cap: undefined as "round" | undefined },
    { key: "protein_meals" as const, label: "含蛋白类餐次", color: "#d6a44e", dash: "0.1 7", width: 3, cap: "round" as "round" | undefined },
  ];
  return <div className="report-chart" role="img" aria-label={`每日安排趋势${simulatedCount ? `（其中 ${simulatedCount} 天为示意数据）` : ""}。${rows.map((item) => `${item.date}${item.simulated ? "（示意）" : ""}已录入${item.meal_count}餐，蔬菜${item.vegetable_meals}餐，蛋白类${item.protein_meals}餐`).join("；")}`}>
    <ResponsiveContainer width="100%" height={208}>
      <LineChart data={rows} margin={{top:14,right:20,left:0,bottom:4}}>
        <CartesianGrid vertical={false} stroke="#dfe8df" strokeDasharray="3 5"/>
        <XAxis dataKey="date" tickFormatter={date=>String(date).slice(5)} minTickGap={18} interval="preserveStartEnd" tick={{fill:"#40594f",fontSize:13}}/>
        <YAxis width={30} allowDecimals={false} tickCount={4} tick={{fill:"#40594f",fontSize:13}}/>
        <Tooltip labelFormatter={(label) => simulatedDates.has(String(label)) ? `${label}（示意）` : String(label)}/>
        {series.map(({key,label,color,dash,width,cap})=><Line key={key} dataKey={key} name={label} unit=" 餐" stroke={color} strokeWidth={width} strokeDasharray={dash} strokeLinecap={cap} dot={{r:3}} isAnimationActive={false}/>)}
      </LineChart>
    </ResponsiveContainer>
    <div className="report-chart-legend">{series.map((item) => <span key={item.key}><i style={{ backgroundColor: item.color }} />{item.label}</span>)}</div>
    {simulatedCount > 0 && <p className="chart-caption chart-caption-demo">近 {TREND_DAYS} 天中 {rows.length - simulatedCount} 天为真实记录，{simulatedCount} 天为按已有记录形态生成的示意数据，仅用于展示变化趋势。</p>}
    {structure.daily_trend.length > TREND_DAYS && <p className="chart-caption">图中展示最近 {TREND_DAYS} 天；结构汇总仍按全部已录入餐次计算。</p>}
  </div>;
}

export function HealthMetricTrendChart({ metrics }: { metrics: PersonalData["metrics"] }) {
  const byCode = new Map<string, PersonalData["metrics"]>();
  for (const metric of metrics) {
    if (metric.value_numeric == null || !metric.sample_date) continue;
    byCode.set(metric.metric_code, [...(byCode.get(metric.metric_code) || []), metric]);
  }
  const series = [...byCode.values()].sort((a, b) => b.length - a.length)[0];
  if (!series || series.length < 2) return <EmptyAnalyticsState title="健康指标趋势尚未形成" text="同一指标至少有两次已确认且带日期的记录时，才展示真实变化趋势。" />;
  const rows = [...series].sort((a, b) => (a.sample_date || "").localeCompare(b.sample_date || ""))
    .map((item) => ({ date: item.sample_date, value: item.value_numeric }));
  const label = series[0].metric_name || series[0].metric_code;
  return <div className="report-chart" role="img" aria-label={`${label}已确认指标趋势。${rows.map((item) => `${item.date}为${item.value}${series[0].unit || ""}`).join("，")}`}>
    <ResponsiveContainer width="100%" height={210}>
      <LineChart data={rows} margin={{ top: 12, right: 12, left: 0, bottom: 0 }}>
        <CartesianGrid strokeDasharray="3 5" vertical={false} stroke="#e2e8e1" />
        <XAxis dataKey="date" interval="preserveStartEnd" minTickGap={14} tick={{ fill: "#40594f", fontSize: 13 }} />
        <YAxis width={45} domain={["auto", "auto"]} tick={{ fill: "#40594f", fontSize: 13 }} />
        <Tooltip formatter={(value) => [`${value} ${series[0].unit || ""}`, label]} />
        <Line type="monotone" dataKey="value" name={label} stroke="#0b6455" strokeWidth={2.5} dot={{ r: 4 }} isAnimationActive={false} />
      </LineChart>
    </ResponsiveContainer>
    <p className="chart-caption">仅展示已确认的同项指标记录，不据此作诊断。</p>
  </div>;
}
