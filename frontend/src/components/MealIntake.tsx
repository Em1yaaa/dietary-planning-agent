import "./meal-intake.css";

type Nutrient = "kcal" | "protein_g" | "fat_g" | "carb_g";
const nutrients: [Nutrient, string, string][] = [
  ["kcal", "能量", "kcal"], ["protein_g", "蛋白质", "g"],
  ["fat_g", "脂肪", "g"], ["carb_g", "碳水化合物", "g"],
];

type Person = {
  participant: string; name: string; status: string; known_intake: Record<Nutrient, number> | null;
  reference: { ranges: Partial<Record<Nutrient, number[]>> } | null; reference_note: string;
  deviation_pct: Partial<Record<Nutrient, number>> | null; portions: Record<string, number>;
};
type Dish = { recipe_id: string; name: string; planned_batches: number; ingredients: {ingredient: string; missing?: string}[] };
type Estimate = { participants: Person[]; dishes: Dish[]; resolved_ingredients: number; total_ingredients: number; basis: string; source: string };

export function MealIntake({ plan }: { plan?: Estimate }) {
  if (!plan?.dishes?.length || !plan.participants?.length) return null;
  const missing = [...new Set(plan.dishes.flatMap(d => d.ingredients.filter(i => i.missing).map(i => i.ingredient)))];
  return <details className="meal-intake">
    <summary>本餐分量与营养估算 <small>已核对 {plan.resolved_ingredients} / {plan.total_ingredients} 项用料</small></summary>
    {plan.participants.map(p => <section key={p.participant}>
      <h4>{p.name} <small>{p.status === "complete" ? "计划摄入" : p.status === "partial" ? "已知食材小计" : "缺少可计算的用量"}</small></h4>
      {p.known_intake && <dl>{nutrients.map(([key, label, unit]) => {
        const range = p.reference?.ranges[key];
        const delta = p.deviation_pct?.[key];
        return <div key={key}><dt>{label}</dt><dd>{Number(p.known_intake![key].toFixed(1))} {unit}</dd>
          {range && <small>参考 {range.map(x => Number(x.toFixed(1))).join("–")} {unit}</small>}
          {delta !== undefined && <small>{delta === 0 ? "在参考范围内" : delta < 0 ? "低于下限 " + Math.abs(delta) + "%" : "高于上限 " + delta + "%"}</small>}
        </div>;
      })}</dl>}
      {p.reference_note && <p>{p.reference_note}</p>}
      <p><b>原方份量</b> {plan.dishes.filter(d => p.portions[d.recipe_id] > 0).map(d =>
        d.name + " × " + Number(p.portions[d.recipe_id].toFixed(3))).join("、") || "暂无适配菜品"}</p>
    </section>)}
    {missing.length > 0 && <p>待核实用量或成分的食材有{missing.join("、")}。</p>}
    <p>{plan.basis} 成分来源为 {plan.source}。</p>
  </details>;
}
