import { Fragment, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import "../admin.css";
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  BarChart3,
  BookOpen,
  Building2,
  CalendarDays,
  Check,
  ChefHat,
  ChevronDown,
  ChevronRight,
  CircleUserRound,
  Clock3,
  Download,
  Heart,
  House,
  FileText,
  ImagePlus,
  KeyRound,
  ListChecks,
  LoaderCircle,
  LockKeyhole,
  MessageSquarePlus,
  Network,
  Pencil,
  Plus,
  Printer,
  Refrigerator,
  CookingPot,
  Save,
  Search,
  ShieldCheck,
  ShoppingBasket,
  Trash2,
  Target,
  UsersRound,
  UserRoundCheck,
  X,
} from "lucide-react";
import { Account, api, clearSession, login, planningTurn, Session } from "../services/api";
import { FOTILE_APPLIANCE_MODELS } from "../data/fotile-appliances.generated";
import { createId } from "../utils/id";
import { DishRequirements } from "./DishRequirements";
import { MealIntake } from "./MealIntake";

import { MemberBreakdown, MemberScoreCard, type HealthScoreDay, memberType } from "./FamilyScores";

type Go = (page: string) => void;
type MenuItem = Record<string, any>;

const recipePlaceholder = "/assets/images/recipes/recipe-placeholder.svg";
function showRecipePlaceholder(event: React.SyntheticEvent<HTMLImageElement>) {
  if (event.currentTarget.getAttribute("src") !== recipePlaceholder) event.currentTarget.src = recipePlaceholder;
}

const fileToBase64 = (file: File) =>
  new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || "").split(",")[1] || "");
    reader.onerror = () => reject(new Error("文件读取失败"));
    reader.readAsDataURL(file);
  });
const MEAL_TYPE_ORDER: Record<string, number> = {
  早餐: 0,
  午餐: 1,
  晚餐: 2,
  夜宵: 3,
};
const sortMeals = (meals: any[]) =>
  [...meals].sort(
    (left, right) =>
      String(left.date).localeCompare(String(right.date), "zh-CN") ||
      (MEAL_TYPE_ORDER[left.meal_type] ?? 99) -
        (MEAL_TYPE_ORDER[right.meal_type] ?? 99) ||
      String(left.id || "").localeCompare(String(right.id || "")),
  );

export function LoginScreen({
  onLogin,
  onBack,
}: {
  onLogin: (session: Session) => void;
  onBack: () => void;
}) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  function fillAccount(name: string, presetPassword: string) {
    setUsername(name);
    setPassword(presetPassword);
    setError("");
  }
  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setLoading(true);
    setError("");
    try {
      onLogin(await login(username, password));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "登录失败");
    } finally {
      setLoading(false);
    }
  };
  return (
    <main className="login-screen">
      <button className="login-back" onClick={onBack}>
        返回品牌首页
      </button>
      <section className="login-card">
        <div className="login-brand" aria-hidden="true">
          <ChefHat />
          <span>方太膳食智研</span>
        </div>
        <p className="login-kicker">家庭膳食智能决策</p>
        <h1>欢迎回来</h1>
        <p>登录后，根据你的健康档案、冰箱食材和时间安排每一餐。</p>
        <form onSubmit={submit}>
          <div className="login-presets" role="group" aria-label="快捷填入账号和密码">
            <button type="button" disabled={loading} onClick={() => fillAccount("user01", "demo-user-password")}><UsersRound aria-hidden="true"/>填入用户账号</button>
            <button type="button" disabled={loading} onClick={() => fillAccount("admin", "demo-admin-password")}><ShieldCheck aria-hidden="true"/>填入管理员账号</button>
          </div>
          <label>
            <span>账号</span>
            <input
              autoFocus
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              autoComplete="username"
              placeholder="请输入账号"
            />
          </label>
          <label>
            <span>密码</span>
            <input
              type="password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              autoComplete="current-password"
              placeholder="请输入密码"
            />
          </label>
          {error && (
            <div className="form-error" role="alert">
              {error}
            </div>
          )}
          <button
            className="primary-wide"
            disabled={loading || !username || !password}
          >
            {loading ? <LoaderCircle className="spin" /> : <LockKeyhole />}
            {loading ? "正在登录" : "进入系统"}
          </button>
        </form>
        <small>账号由系统管理员分配，密码仅在服务器端加密校验。</small>
      </section>
    </main>
  );
}

function useUserResource<T>(path: string, revision = 0) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let active = true;
    setError("");
    api<T>(path)
      .then(value => { if (active) setData(value); })
      .catch(reason => { if (active) setError(reason instanceof Error ? reason.message : "数据加载失败"); });
    return () => { active = false; };
  }, [path, revision, attempt]);
  return { data, error, reload: () => setAttempt(n => n + 1) };
}

export function UserHome({ account, go, openPlan }: { account: Account; go: Go; openPlan:(id:string)=>void }) {
  const { data, error, reload } = useUserResource<Record<string, any>>("/api/v1/me/home");
  const summary = data?.profile_summary || {};
  return (
    <div className="product-page">
      <header className="product-hero">
        <div>
          <p>你好，{account.username}</p>
          <h1>今天想吃点什么？</h1>
          <span>
            从身体状态、家里现有食材和今天的时间出发，安排一顿真正适合你的饭。
          </span>
        </div>
        <div className="home-wellness">
          <img
            className="home-wellness-avatar"
            src={`${import.meta.env.BASE_URL}assets/shanbao/shanbao-head.png`}
            alt="膳宝头像"
          />
          <b>安心吃好每一餐</b>
        </div>
      </header>
      <section className="quick-plan-grid home-shortcuts" aria-label="常用功能">
        {[
          { page: "健康概览", icon: Activity, title: "查看健康概览", hint: "查看今天的安排与饮食结构", tone: "jade" },
          { page: "单人规划", icon: ChefHat, title: "安排今晚晚餐", hint: "边聊边调整今晚的菜单", tone: "amber" },
          { page: "家庭食材", icon: Refrigerator, title: "看看冰箱能做什么", hint: data ? `已记录 ${data.fridge_count} 种食材` : "盘点家里现有的食材", tone: "sage" },
          { page: "膳食计划", icon: CalendarDays, title: "规划未来几天", hint: "安排未来三天或七天的三餐", tone: "slate" },
          { page: "家庭健康", icon: UsersRound, title: "管理家庭健康与共餐", hint: "查看家人档案与共餐安排", tone: "sage" },
          { page: "营养报告", icon: FileText, title: "生成健康营养报告", hint: "汇总个人或全家的营养情况", tone: "slate" },
          { page: "我的厨房", icon: CookingPot, title: "智能厨电", hint: "管理家中设备，查看菜谱适配建议", tone: "amber" },
          { page: "菜谱库", icon: BookOpen, title: "菜谱知识库", hint: "按菜名或食材查找做法与收藏", tone: "jade" },
        ].map(({ page, icon: Icon, title, hint, tone }) => (
          <button type="button" key={page} className={`shortcut-${tone}`} onClick={() => go(page)}>
            <span className="shortcut-icon"><Icon aria-hidden="true" /></span>
            <ArrowRight className="shortcut-arrow" aria-hidden="true" />
            <span className="shortcut-copy"><b>{title}</b><small>{hint}</small></span>
          </button>
        ))}
      </section>
      {error ? <LoadError message={error} retry={reload}/> : !data ? <Loading text="正在读取健康档案和最近方案"/> : <div className="home-columns">
        <article className="product-card health-summary">
          <div className="card-title">
            <div>
              <h2>我的健康边界</h2>
              <p>推荐时会持续遵守</p>
            </div>
            <ShieldCheck />
          </div>
          <dl>
            <div>
              <dt>健康状态</dt>
              <dd>{(summary.health_status || []).join("、") || "普通健康"}</dd>
            </div>
            <div>
              <dt>需要避开</dt>
              <dd>{(summary.allergens || []).join("、") || "暂无过敏食材"}</dd>
            </div>
            <div>
              <dt>近期目标</dt>
              <dd>{(summary.goals || []).join("、") || "均衡饮食"}</dd>
            </div>
            <div>
              <dt>口味偏好</dt>
              <dd>{summary.taste || "家常"}</dd>
            </div>
          </dl>
        </article>
        <article className="product-card recent-plans">
          <div className="card-title">
            <div>
              <h2>最近方案</h2>
              <p>随时接着使用</p>
            </div>
            <button onClick={() => go("我的方案")}>查看全部</button>
          </div>
          {data?.recent_plans?.length ? (
            data.recent_plans.map((plan: any) => (
              <button onClick={()=>openPlan(plan.id)} className="recent-plan" key={plan.id}>
                <CalendarDays />
                <span>
                  <b>{plan.title}</b>
                  <small>
                    {plan.start_date} · {plan.days} 天
                  </small>
                </span>
              <ArrowRight/></button>
            ))
          ) : (
            <Empty text="还没有保存的膳食方案" />
          )}
        </article>
      </div>}
    </div>
  );
}


function Empty({ text }: { text: string }) {
  return (
    <div className="product-empty">
      <ChefHat />
      <p>{text}</p>
    </div>
  );
}
function Loading({ text = "正在准备" }: { text?: string }) {
  return (
    <div className="product-loading" role="status">
      <LoaderCircle className="spin" />
      <span>{text}</span>
    </div>
  );
}

function LoadError({ message, retry }: { message: string; retry: () => void }) {
  return <div className="user-load-error">
    <span role="alert">{message}</span>
    <button type="button" className="outline-action" onClick={retry}>重新加载</button>
  </div>;
}

export function FridgePage() {
  const { data: items, error, reload } = useUserResource<any[]>("/api/v1/fridge");
  const [busy, setBusy] = useState(false), [message, setMessage] = useState("");
  const ingredientInput = useRef<HTMLInputElement>(null);
  const [name, setName] = useState(""),
    [quantity, setQuantity] = useState(""),
    [unit, setUnit] = useState(""),
    [expire, setExpire] = useState("");
  const [editing, setEditing] = useState("");
  const clearForm = () => {
    setName("");
    setQuantity("");
    setUnit("");
    setExpire("");
    setEditing("");
  };
  const add = async (event: React.FormEvent) => {
    event.preventDefault();
    if (busy || !name.trim()) return;
    setBusy(true);
    setMessage("");
    const body = JSON.stringify({
      ingredient_name: name.trim(),
      quantity: quantity ? Number(quantity) : null,
      unit: unit || null,
      expire_date: expire || null,
    });
    try {
      await api(editing ? `/api/v1/fridge/${editing}` : "/api/v1/fridge", {
        method: editing ? "PATCH" : "POST", body,
      });
      setMessage(editing ? "食材信息已更新" : "食材已放入冰箱");
      clearForm();
      reload();
    } catch (reason) { setMessage(reason instanceof Error ? reason.message : "食材保存失败"); }
    finally { setBusy(false); }
  };
  const edit = (item: any) => {
    setEditing(item.id);
    setName(item.ingredient_name);
    setQuantity(item.quantity == null ? "" : String(item.quantity));
    setUnit(item.unit || "");
    setExpire(item.expire_date || "");
    ingredientInput.current?.focus();
  };
  const remove = async (id: string) => {
    if (busy) return;
    setBusy(true);
    setMessage("");
    try {
      await api(`/api/v1/fridge/${id}`, { method: "DELETE" });
      if (editing === id) clearForm();
      setMessage("食材已移除");
      reload();
    } catch (reason) { setMessage(reason instanceof Error ? reason.message : "食材移除失败"); }
    finally { setBusy(false); }
  };
  return (
    <div className="product-page">
      <PageIntro
        title="家庭食材中心"
        text="记录家里现有的主要食材，推荐时会优先考虑，但不会越过健康与忌口边界。"
      />
      <form className="fridge-form product-card" onSubmit={add}>
        <label>
          <span>食材</span>
          <input
            ref={ingredientInput}
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="例如：番茄"
          />
        </label>
        <label>
          <span>数量</span>
          <input
            type="number"
            min="0"
            step="any"
            value={quantity}
            onChange={(e) => setQuantity(e.target.value)}
            placeholder="可不填"
          />
        </label>
        <label>
          <span>单位</span>
          <input
            value={unit}
            onChange={(e) => setUnit(e.target.value)}
            placeholder="个、克、盒"
          />
        </label>
        <label>
          <span>保鲜日期</span>
          <input
            type="date"
            value={expire}
            onChange={(e) => setExpire(e.target.value)}
          />
        </label>
        <button disabled={busy || !name.trim()}>
          {editing ? <Pencil /> : <Plus />}
          {editing ? "保存修改" : "放入冰箱"}
        </button>
        {editing && (
          <button className="fridge-cancel" type="button" onClick={clearForm} disabled={busy}>
            取消
          </button>
        )}
      </form>
      {message && <p className="gentle-message" role="status">{message}</p>}
      {error ? <LoadError message={error} retry={reload}/> : !items ? (
        <Loading text="正在打开冰箱" />
      ) : items.length ? (
        <div className="fridge-grid">
          {items.map((item) => (
            <article className="fridge-item product-card" key={item.id}>
              <Refrigerator />
              <div>
                <h3>{item.ingredient_name}</h3>
                <p>
                  {item.quantity != null
                    ? `${item.quantity}${item.unit || ""}`
                    : "数量未记录"}
                </p>
                <small>
                  {item.expire_date
                    ? `建议在 ${item.expire_date} 前使用`
                    : "未设置保鲜日期"}
                </small>
              </div>
              <div className="item-actions">
                <button
                  disabled={busy}
                  onClick={() => edit(item)}
                  aria-label={`编辑${item.ingredient_name}`}
                >
                  <Pencil />
                </button>
                <button
                  disabled={busy}
                  onClick={() => remove(item.id)}
                  aria-label={`删除${item.ingredient_name}`}
                >
                  <Trash2 />
                </button>
              </div>
            </article>
          ))}
        </div>
      ) : (
        <Empty text="冰箱还是空的，先添加几样常用食材吧" />
      )}
    </div>
  );
}

function PageIntro({
  title,
  text,
  action,
}: {
  title: string;
  text: string;
  action?: React.ReactNode;
}) {
  return (
    <header className="page-intro">
      <div>
        <h1>{title}</h1>
        <p>{text}</p>
      </div>
      {action}
    </header>
  );
}

const goalLabel = (goals: any[], code: string) =>
  goals.find((item) => item.code === code)?.label || code;

function MetricTrend({ metrics }: { metrics: any[] }) {
  const groups = useMemo(() => {
    const values: Record<string, any[]> = {};
    metrics.forEach((item) => {
      if (item.value_numeric === null || !item.sample_date) return;
      (values[item.metric_code] ||= []).push(item);
    });
    return Object.values(values).filter((items) => items.length > 1);
  }, [metrics]);
  if (!groups.length) return null;
  return (
    <section className="health-trends product-card">
      <div className="card-title">
        <div><h2>近期指标变化</h2><p>仅展示两个及以上真实数据点</p></div>
        <Activity />
      </div>
      <div className="trend-cards">
        {groups.map((items) => {
          const sorted = [...items].sort((a, b) => String(a.sample_date).localeCompare(String(b.sample_date)));
          const values = sorted.map((item) => Number(item.value_numeric));
          const minimum = Math.min(...values), maximum = Math.max(...values);
          const points = values.map((value, index) => {
            const x = values.length === 1 ? 50 : 8 + (index / (values.length - 1)) * 84;
            const y = maximum === minimum ? 50 : 84 - ((value - minimum) / (maximum - minimum)) * 68;
            return `${x},${y}`;
          }).join(" ");
          return (
            <article key={sorted[0].metric_code}>
              <header><b>{sorted[0].metric_name}</b><span>{sorted.at(-1)?.value_numeric} {sorted.at(-1)?.unit}</span></header>
              <svg viewBox="0 0 100 100" role="img" aria-label={`${sorted[0].metric_name}变化折线图`}>
                <polyline points={points} />
                {points.split(" ").map((point, index) => {
                  const [cx, cy] = point.split(",");
                  return <circle key={index} cx={cx} cy={cy} r="2.6" />;
                })}
              </svg>
              <footer>{sorted.map((item) => <span key={item.id}>{item.sample_date}<b>{item.value_numeric}</b></span>)}</footer>
            </article>
          );
        })}
      </div>
    </section>
  );
}

export function FamilyHealthPage({ onRecipe }: { onRecipe: (id: string) => void }) {
  const [households, setHouseholds] = useState<any[]>([]),
    [household, setHousehold] = useState<any>(null),
    [goals, setGoals] = useState<any[]>([]),
    [selectedMember, setSelectedMember] = useState<any>(null),
    [report, setReport] = useState<any>(null),
    [meal, setMeal] = useState<any>(null),
    [initializing, setInitializing] = useState(true),
    [initialError, setInitialError] = useState(""),
    [attempt, setAttempt] = useState(0),
    [conversationId, setConversationId] = useState(createId),
    [conversationMessages, setConversationMessages] = useState<any[]>([]),
    [loading, setLoading] = useState(""),
    [message, setMessage] = useState("");
  const mealGeneration = useRef(0);
  useEffect(() => {
    const changeModel = () => {
      mealGeneration.current++;
      setConversationId(createId()); setConversationMessages([]); setMeal(null);
      setLoading(value => value === "meal" ? "" : value);
    };
    window.addEventListener("dietary-model-changed", changeModel);
    return () => window.removeEventListener("dietary-model-changed", changeModel);
  }, []);
  const [householdName, setHouseholdName] = useState("我的家庭"),
    [memberName, setMemberName] = useState(""),
    [relationship, setRelationship] = useState("本人"),
    [age, setAge] = useState(""),
    [allergies, setAllergies] = useState(""),
    [dislikes, setDislikes] = useState(""),
    [conditions, setConditions] = useState(""),
    [memberGoals, setMemberGoals] = useState<string[]>(["GENERAL_HEALTH"]),
    [mealQuery, setMealQuery] = useState("今晚安排一桌清淡家常饭，兼顾全家健康情况"),
    [participants, setParticipants] = useState<string[]>([]);

  const [adding, setAdding] = useState(false), [range, setRange] = useState<7 | 30>(7);
  const scored: {member: any; history: HealthScoreDay[]}[] = useMemo(() =>
    (household?.members || []).map((member: any) => ({member, history: member.score_history || []})),
    [household]);
  const recorded = scored.filter(row => row.history.length > 0);
  const total = recorded.reduce((sum, row) => sum + row.history[row.history.length - 1].score, 0);
  const domain: [number,number] = scored.reduce(([low, high], row) => {
    const points = row.history.map(day => day.score);
    return [Math.min(low, 5*Math.floor(Math.min(...points)/5)), Math.max(high, 5*Math.ceil(Math.max(...points)/5))];
  }, [80,90] as [number,number]);
  const selectedHistory = scored.find(row => row.member.id === selectedMember?.id)?.history || [];
  const selectedScore = selectedHistory[selectedHistory.length - 1];
  const detailRef = useRef<HTMLElement>(null);
  const memberRequest = useRef(0);
  const [openingMember, setOpeningMember] = useState(false);
  useEffect(() => { if (selectedMember) detailRef.current?.scrollIntoView({block: "start"}); }, [selectedMember?.id]);

  const loadHousehold = async (id: string) => {
    const value = await api<any>(`/api/v1/households/${id}`);
    setHousehold(value);
    const ids: string[] = value.members.map((item: any) => item.id);
    const previous = new Set<string>((household?.members || []).map((item:any)=>item.id));
    setParticipants(current=>ids.filter(id=>!previous.has(id) || current.includes(id)));
    if (selectedMember) {
      const refreshed = value.members.find((item: any) => item.id === selectedMember.id);
      if (refreshed) setSelectedMember(await api(`/api/v1/household-members/${refreshed.id}`));
    }
  };
  const refresh = async () => {
    const [items, goalData] = await Promise.all([
      api<any[]>("/api/v1/households"), api<any>("/api/v1/health-goals"),
    ]);
    setHouseholds(items); setGoals(goalData.items || []);
    if (items.length) await loadHousehold(items[0].id);
  };
  const familyFeatureError = (reason: unknown, fallback: string) => {
    const detail = reason instanceof Error ? reason.message : fallback;
    return /not found|404/i.test(detail)
      ? "当前后端仍是旧版本，尚未加载家庭健康接口。请先一键停止，再重新一键启动。"
      : detail;
  };
  useEffect(() => {
    setInitializing(true);
    setInitialError("");
    refresh()
      .catch((reason) => setInitialError(familyFeatureError(reason, "家庭健康数据加载失败")))
      .finally(() => setInitializing(false));
  }, [attempt]);

  const createHousehold = async (event: React.FormEvent) => {
    event.preventDefault(); setLoading("household"); setMessage("");
    try {
      const created = await api<any>("/api/v1/households", { method: "POST", body: JSON.stringify({ name: householdName }) });
      setHouseholds([created]); await loadHousehold(created.id);
      setMessage(`“${created.name}”已创建，可以继续添加家庭成员。`);
    } catch (reason) { setMessage(familyFeatureError(reason, "创建失败")); }
    finally { setLoading(""); }
  };
  const addMember = async (event: React.FormEvent) => {
    event.preventDefault(); if (!household) return; setLoading("member"); setMessage("");
    try {
      await api(`/api/v1/households/${household.id}/members`, {
        method: "POST", body: JSON.stringify({
          display_name: memberName.trim(), relationship, age: age ? Number(age) : null,
          member_type: memberType(relationship, age === "" ? null : Number(age)),
          goals: memberGoals,
          allergies: allergies.split(/[、,，]/).map((x) => x.trim()).filter(Boolean),
          dislikes: dislikes.split(/[、,，]/).map((x) => x.trim()).filter(Boolean),
          diagnosed_conditions: conditions.split(/[、,，]/).map((x) => x.trim()).filter(Boolean),
        }),
      });
      setMemberName(""); setAge(""); setAllergies(""); setDislikes(""); setConditions(""); setRelationship("本人"); setMemberGoals(["GENERAL_HEALTH"]); setAdding(false); await loadHousehold(household.id);
      setMessage("家庭成员已加入，后续共餐会使用其已确认的健康信息。 ");
    } catch (reason) { setMessage(reason instanceof Error ? reason.message : "添加失败"); }
    finally { setLoading(""); }
  };
  const openMember = async (id: string) => {
    if (loading) return;
    const request = ++memberRequest.current;
    setOpeningMember(true);
    try {
      const value = await api(`/api/v1/household-members/${id}`);
      if (request === memberRequest.current) { setSelectedMember(value); setReport(null); detailRef.current?.scrollIntoView({block:"start"}); }
    } catch (reason) { if (request === memberRequest.current) setMessage(reason instanceof Error ? reason.message : "成员档案加载失败"); }
    finally { if (request === memberRequest.current) setOpeningMember(false); }
  };
  const uploadReport = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file || !selectedMember || !household) return;
    if (file.size > 8 * 1024 * 1024) { setMessage("请选择 8 MB 以内的体检报告"); event.target.value = ""; return; }
    setLoading("report"); setMessage("");
    try {
      const value = await api<any>("/api/v1/health-reports", {
        method: "POST", body: JSON.stringify({
          household_id: household.id, member_id: selectedMember.id,
          filename: file.name, content_type: file.type, content_base64: await fileToBase64(file),
          report_date: new Date().toISOString().slice(0, 10),
        }),
      });
      setReport({ ...value, metrics: (value.metrics || []).map((item: any) => ({ ...item, decision: "CONFIRM" })) }); setMessage(value.summary);
    } catch (reason) { setMessage(reason instanceof Error ? reason.message : "报告上传失败"); }
    finally { setLoading(""); event.target.value = ""; }
  };
  const confirmReport = async () => {
    if (!report?.metrics?.length) return; setLoading("confirm");
    try {
      const value = await api<any>(`/api/v1/health-reports/${report.id}/confirm`, {
        method: "POST", body: JSON.stringify({ decisions: report.metrics.map((item: any) => ({
          metric_id: item.id, action: item.decision || "CONFIRM",
          value_numeric: item.value_numeric === "" || item.value_numeric == null ? null : Number(item.value_numeric),
          unit: item.unit || null,
        })) }),
      });
      setReport(value); setSelectedMember(await api(`/api/v1/household-members/${selectedMember.id}`));
      await loadHousehold(household.id); setMessage("指标已由你确认，后续膳食建议将引用这些结构化记录。 ");
    } catch (reason) { setMessage(reason instanceof Error ? reason.message : "确认失败"); }
    finally { setLoading(""); }
  };
  const deleteReport = async () => {
    if (!report || !window.confirm("删除这份体检报告及其识别指标？此操作无法撤销。")) return;
    setLoading("delete-report");
    try {
      await api(`/api/v1/health-reports/${report.id}`, { method: "DELETE" });
      setReport(null); setSelectedMember(await api(`/api/v1/household-members/${selectedMember.id}`));
      await loadHousehold(household.id); setMessage("体检报告及其结构化指标已删除。 ");
    } catch (reason) { setMessage(reason instanceof Error ? reason.message : "删除失败"); }
    finally { setLoading(""); }
  };
  const generateMeal = async (event: React.FormEvent) => {
    event.preventDefault(); if (!household) return; setLoading("meal"); setMessage("");
    const generation = mealGeneration.current;
    const userMessage = { id: createId(), role: "user", content: mealQuery };
    setConversationMessages((current) => [...current, userMessage]);
    try {
      const value = await planningTurn(`/api/v1/household-conversations/${conversationId}/turns`, {
        method: "POST", body: JSON.stringify({
          household_id: household.id, participant_ids: participants, query: mealQuery,
          message: mealQuery, dish_count: 4, client_message_id: userMessage.id, use_account_model: true,
        }),
      });
      if (generation !== mealGeneration.current) return;
      setMeal({ ...value, shared_dishes: value.current_menu || value.menu || [] });
      setConversationMessages((current) => [...current, {
        id: createId(), role: "assistant", content: value.assistant_message || "菜单已根据全家需求更新。",
      }]);
      setMealQuery("");
    } catch (reason) {
      if (generation !== mealGeneration.current) return;
      setConversationMessages((current) => current.filter((item) => item.id !== userMessage.id));
      setMessage(reason instanceof Error ? reason.message : "家庭菜单生成失败");
    }
    finally { if (generation === mealGeneration.current) setLoading(""); }
  };
  const restartMealConversation = () => {
    setConversationId(createId()); setConversationMessages([]); setMeal(null);
    setMealQuery("今晚安排一桌清淡家常饭，兼顾全家健康情况"); setMessage("已开始新的家庭共餐对话。 ");
  };

  if (initializing) return <Loading text="正在读取家庭健康空间" />;
  if (initialError) return <LoadError message={initialError} retry={() => setAttempt(n => n + 1)}/>;

  if (!households.length && !household) return (
    <div className="product-page family-health-page">
      <header className="page-intro"><div><p>家庭健康</p><h1>先建立你的家庭</h1><span>使用昵称即可，不要求填写真实姓名。</span></div><House /></header>
      <form className="family-onboarding product-card" onSubmit={createHousehold}>
        <House /><div><h2>创建家庭健康空间</h2><p>健康数据仅用于当前账号的膳食辅助决策。</p></div>
        <label><span>家庭名称</span><input required value={householdName} onChange={(e) => setHouseholdName(e.target.value)} /></label>
        <button disabled={loading === "household" || !householdName.trim()}>{loading === "household" ? <><LoaderCircle className="spin" />正在创建</> : "创建家庭"}</button>
        {message && <p className="family-create-feedback" role="status" aria-live="polite">{message}</p>}
      </form>
    </div>
  );

  return (
    <div className="product-page family-health-page">
      <header className="product-hero family-hero">
        <div><p>家庭健康</p><h1>{household?.name || "我的家庭"}</h1><span>把每个人不同的健康边界，协调成一桌可以共同享用的饭。</span></div>
        <div className="family-overview"><span>家庭综合健康分</span><b>{recorded.length ? Math.round(total / recorded.length) : "—"}</b><span>{scored.length} 位成员 · {recorded.length ? `成员总分 ${total} / ${recorded.length * 100}` : "暂无评分记录"}</span><small>{household?.attention_count || 0} 项已确认指标需要关注</small></div>
      </header>
      <div className="medical-notice"><ShieldCheck /><span>本系统提供饮食与生活方式辅助信息，不用于疾病诊断或替代医生诊疗。</span></div>
      {message && <p className="inline-feedback" role="status">{message}</p>}
      <div className="family-score-tools"><h2>成员健康趋势</h2><div className="period-switch" aria-label="得分趋势周期">
        {([7,30] as const).map(n=><button key={n} aria-pressed={range===n} className={range===n?"active":""} onClick={()=>setRange(n)}>近 {n} 天</button>)}
      </div><button className="outline-action" aria-expanded={adding} onClick={()=>setAdding(!adding)}>{adding?<X/>:<Plus/>}{adding?"收起表单":"添加家庭成员"}</button></div>
      {adding && <form className="add-member-card product-card" onSubmit={addMember}>
          <b>新成员档案</b>
          <label>成员昵称<input autoFocus required maxLength={80} value={memberName} onChange={(e) => setMemberName(e.target.value)} placeholder="昵称，如妈妈、宝宝" /></label>
          <div className="member-relationship-age"><label>成员关系<select value={relationship} onChange={(e) => setRelationship(e.target.value)}>{["本人", "父亲", "母亲", "配偶", "儿子", "女儿", "祖父母", "其他"].map((x) => <option key={x}>{x}</option>)}</select></label><label>年龄<input type="number" min="0" max="120" value={age} onChange={(e) => setAge(e.target.value)} placeholder="年龄" /></label></div>
          <label>健康目标<select value={memberGoals[0]} onChange={(e) => setMemberGoals([e.target.value])}>{goals.map((goal) => <option value={goal.code} key={goal.code}>{goal.label}</option>)}</select></label>
          <label>过敏食材<input value={allergies} onChange={(e) => setAllergies(e.target.value)} placeholder="可选，多项用顿号分隔" /></label>
          <label>明确忌口<input value={dislikes} onChange={(e) => setDislikes(e.target.value)} placeholder="可选" /></label>
          <label>医生明确诊断<input value={conditions} onChange={(e) => setConditions(e.target.value)} placeholder="可选" /></label>
          <button disabled={!!loading || openingMember || !memberName.trim()}>加入家庭</button>
        </form>}
      <section className="family-score-grid">
        {scored.map(({member,history}, index) => <MemberScoreCard key={member.id} member={member} history={history} index={index} days={range} domain={domain}
          disabled={!!loading} selected={selectedMember?.id===member.id} open={()=>openMember(member.id)} goals={(member.goals || []).map((code:string)=>goalLabel(goals,code)).join("、") || "保持健康"}/>)}
        {!scored.length && <Empty text="添加第一位家庭成员后即可查看健康趋势" />}
      </section>
      {selectedMember && <>
        <section ref={detailRef} className="member-health-detail product-card">
          <div className="card-title"><div><h2>{selectedMember.display_name}的健康档案</h2><p>诊断信息与体检观察指标分开记录</p></div><Target /></div>
          {selectedScore && <MemberBreakdown member={selectedMember} day={selectedScore}/>}
          <div className="member-profile-line"><span>{selectedMember.relationship}{selectedMember.age != null && " · "+selectedMember.age+" 岁"}</span>
            {!!selectedMember.preferences?.length && <span>偏好 · {selectedMember.preferences.join("、")}</span>}
            {!!selectedMember.allergies?.length && <span>过敏食材 · {selectedMember.allergies.join("、")}</span>}
            {!!selectedMember.dislikes?.length && <span>忌口 · {selectedMember.dislikes.join("、")}</span>}</div>
          <div className="health-detail-columns">
            <div><h3>当前健康目标</h3><div className="goal-pills">{selectedMember.goals.map((code: string) => <span key={code}>{goalLabel(goals, code)}</span>)}</div></div>
            <div><h3>已确认指标</h3><p>{selectedMember.confirmed_metrics?.length ? `${selectedMember.confirmed_metrics.length} 项结构化记录` : "尚无已确认体检指标"}</p></div>
            <label className="report-upload"><input type="file" accept=".pdf,.jpg,.jpeg,.png,.webp" onChange={uploadReport} disabled={!!loading || openingMember} /><FileText /><span><b>{loading === "report" ? "正在识别" : "上传体检报告"}</b><small>PDF、JPG、PNG、WebP，最大 8MB</small></span></label>
          </div>
          {!!selectedMember.dietary_guidance?.length && <div className="diet-guidance"><h3>饮食关注</h3>{selectedMember.dietary_guidance.map((item: any) => <article key={item.rule_id}><b>{item.title}</b><p>{[...(item.strategy.prefer || []).map((x: string) => `优先：${x}`), ...(item.strategy.reduce || []).map((x: string) => `减少：${x}`)].join("；")}</p><small>来源：{item.evidence.organization} · {item.evidence.document}</small></article>)}</div>}
        </section>
        <MetricTrend metrics={selectedMember.confirmed_metrics || []} />
      </>}
      {report && <section className="report-review product-card">
        <div className="card-title"><div><h2>报告识别结果</h2><p>自动识别不会直接写入档案，请逐项核对</p></div><button className="delete-report-button" type="button" onClick={deleteReport} disabled={!!loading || openingMember}><Trash2 />删除报告</button></div>
        {report.metrics?.length ? <>
          <div className="metric-review-list">{report.metrics.map((item: any, index: number) => <article className={item.decision === "IGNORE" ? "ignored" : ""} key={item.id}><div><b>{item.metric_name}</b><small>原始名称：{item.raw_name}</small></div><label className="metric-value-edit"><input type="number" step="any" value={item.value_numeric ?? ""} disabled={item.decision === "IGNORE"} aria-label={`修改${item.metric_name}数值`} onChange={(event) => setReport((current: any) => ({ ...current, metrics: current.metrics.map((metric: any, metricIndex: number) => metricIndex === index ? { ...metric, value_numeric: event.target.value } : metric) }))} /><span>{item.unit || "未识别单位"}</span></label><span>{item.reference_text ? `报告参考：${item.reference_text}` : "报告未提供参考区间"}</span><div className="metric-review-action"><em className={item.abnormal_flag.toLowerCase()}>{item.abnormal_flag === "HIGH" ? "高于报告范围" : item.abnormal_flag === "LOW" ? "低于报告范围" : item.abnormal_flag === "NORMAL" ? "报告范围内" : "待人工确认"}</em><button type="button" onClick={() => setReport((current: any) => ({ ...current, metrics: current.metrics.map((metric: any, metricIndex: number) => metricIndex === index ? { ...metric, decision: metric.decision === "IGNORE" ? "CONFIRM" : "IGNORE" } : metric) }))}>{item.decision === "IGNORE" ? "恢复" : "忽略"}</button></div></article>)}</div>
          {report.status !== "CONFIRMED" && <button className="primary-wide" onClick={confirmReport} disabled={!!loading || openingMember}>{loading === "confirm" ? "正在保存" : "保存确认与修改"}</button>}
        </> : <div className="report-empty"><AlertTriangle /><p>未能可靠识别结构化指标。请上传文字清晰的报告，系统不会猜测缺失数据。</p></div>}
      </section>}
      {!!household?.members?.length && <section className="household-meal-builder product-card">
        <div className="card-title"><div><h2>家庭共餐对话</h2><p>可以继续追加要求、局部替换或否定方案，系统会保留前文约束</p></div><button className="restart-family-chat" type="button" disabled={loading === "meal"} onClick={restartMealConversation}>新对话</button></div>
        <div className="participant-picker">{household.members.map((item: any) => <label key={item.id}><input type="checkbox" disabled={loading === "meal"} checked={participants.includes(item.id)} onChange={(e) => setParticipants((current) => e.target.checked ? [...current, item.id] : current.filter((id) => id !== item.id))} /><span>{item.display_name}</span></label>)}</div>
        {!!conversationMessages.length && <div className="family-chat-history">{conversationMessages.map((item) => <article className={item.role} key={item.id}><b>{item.role === "user" ? "我的要求" : "膳食助手"}</b><p>{item.content}</p></article>)}</div>}
        <form onSubmit={generateMeal}><textarea required disabled={loading === "meal"} aria-label="家庭共餐需求" value={mealQuery} onChange={(e) => setMealQuery(e.target.value)} placeholder={meal ? "继续说：少放辣、把鱼换掉、回到上一版……" : "描述这一餐的时间、口味和场景"} /><button disabled={!!loading || openingMember || !participants.length || !mealQuery.trim()}>{loading === "meal" ? "正在协调全家需求" : meal ? "继续调整" : "安排这顿家庭饭"}</button></form>
        {meal && <div className="household-meal-result">
          <h3>全家共享</h3><div className="shared-dish-grid">{(meal.shared_dishes || []).map((dish: any) => <button key={dish.recipe_id} onClick={() => onRecipe(dish.recipe_id)}><b>{dish.name}</b><DishRequirements labels={dish.matched_requirements}/><span>{dish.ingredients?.slice(0, 6).join("、")}</span><small>{dish.ingredient_readiness?.summary || "可查看食材准备情况"}{dish.appliance_suggestions?.[0] ? ` · 适合${dish.appliance_suggestions[0].appliance_name}` : ""}</small></button>)}</div>
          <h3>成员适配</h3><div className="member-adjustments">{(meal.member_adjustments || []).map((item: any) => <article key={item.member_id}><b>{item.display_name}</b><p>{item.focus?.join("、") || "保持食物多样"}</p><small>{item.portion_guidance}</small></article>)}</div>
          <MealIntake plan={meal.intake_plan ?? meal.numeric_nutrition}/>
          {!!meal.conflict_explanations?.length && <div className="conflict-note"><AlertTriangle />{meal.conflict_explanations.map((item: any) => item.resolution).join("；")}</div>}
        </div>}
      </section>}
    </div>
  );
}

const applianceCategories: Record<string, string> = { FRIDGE: "冰箱", OVEN: "烤箱", STEAMER: "蒸箱", STEAM_OVEN: "蒸烤一体机", STOVE: "灶具", OTHER: "其他设备" };

/** 该品类官网热门型号（含实数产品图），下拉可选，也可手动填写自己的型号 */
const applianceModelsFor = (category: string) => FOTILE_APPLIANCE_MODELS[category] || [];
function findApplianceModel(category: string, model?: string | null) {
  const value = (model || "").trim().toLowerCase();
  if (!value) return undefined;
  return applianceModelsFor(category).find(row => row.model.toLowerCase() === value);
}
/** 卡片主图：优先匹配具体型号，其次用该品类的热门型号图 */
function appliancePhoto(category: string, model?: string | null) {
  return (findApplianceModel(category, model) || applianceModelsFor(category)[0])?.image || "";
}

export function KitchenPage() {
  const [households, setHouseholds] = useState<any[]>([]),
    [householdId, setHouseholdId] = useState(""),
    [items, setItems] = useState<any[]>([]),
    [category, setCategory] = useState("STEAM_OVEN"),
    [displayName, setDisplayName] = useState("方太蒸烤一体机"),
    [model, setModel] = useState(""),
    [message, setMessage] = useState("");
  const [busy, setBusy] = useState("");
  const [loading, setLoading] = useState(true), [loadError, setLoadError] = useState(""), [attempt, setAttempt] = useState(0);
  const remove = async (item: any) => {
    if (busy || !window.confirm("从我的厨房移除“" + item.display_name + "”？")) return;
    setBusy(item.id);
    try {
      await api(`/api/v1/households/${householdId}/appliances/${item.id}`, {method:"DELETE"});
      setItems(current=>current.filter(row=>row.id!==item.id)); setMessage("设备已移除");
    } catch (reason) { setMessage(reason instanceof Error ? reason.message : "移除失败"); }
    finally { setBusy(""); }
  };
  const load = async (id: string) => { setItems(await api(`/api/v1/households/${id}/appliances`)); };
  useEffect(() => {
    let active = true;
    setLoading(true);
    setLoadError("");
    api<any[]>("/api/v1/households").then(async value => {
      const id = value[0]?.id || "";
      const devices = id ? await api<any[]>(`/api/v1/households/${id}/appliances`) : [];
      if (active) { setHouseholds(value); setHouseholdId(id); setItems(devices); }
    }).catch(reason => { if (active) setLoadError(reason.message || "厨房设备加载失败"); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [attempt]);
  const submit = async (event: React.FormEvent) => {
    event.preventDefault(); if (!householdId || busy || !displayName.trim()) return;
    setBusy("add");
    try {
      await api(`/api/v1/households/${householdId}/appliances`, { method: "POST", body: JSON.stringify({ brand: "方太", category, display_name: displayName, model: model || null, capabilities: {}, source: "USER_CONFIRMED" }) });
      setModel(""); setMessage("设备已加入家庭厨房，菜谱详情将展示适配建议。 "); await load(householdId);
    } catch (reason) { setMessage(reason instanceof Error ? reason.message : "添加失败"); }
    finally { setBusy(""); }
  };
  const modelChoices = applianceModelsFor(category);
  const pickedModel = findApplianceModel(category, model);
  return <div className="product-page kitchen-page">
    <header className="product-hero kitchen-hero"><div><p>我的厨房</p><h1>让菜谱适配家里的设备</h1><span>记录家里的厨电，查看每道菜适合的设备和烹饪方式。</span></div><div className="home-wellness"><CookingPot /><b>设备适配建议</b></div></header>
    {message && <p className="inline-feedback" role="status">{message}</p>}
    {loading ? <Loading text="正在读取家庭厨电"/> : loadError ? <LoadError message={loadError} retry={() => setAttempt(n => n + 1)}/> : !households.length ? <section className="product-card kitchen-empty"><House /><h2>请先创建家庭</h2><p>在“家庭健康”页面创建家庭后即可维护厨房设备。</p></section> : <>
      <form className="appliance-form product-card" onSubmit={submit}>
        <div><CookingPot /><span><b>添加家庭厨电</b><small>型号可选，只记录你确认存在的设备</small></span></div>
        <label><span>设备类型</span><select value={category} onChange={(e) => { setCategory(e.target.value); setDisplayName(`方太${applianceCategories[e.target.value]}`); setModel(""); }}>{Object.entries(applianceCategories).map(([code, label]) => <option value={code} key={code}>{label}</option>)}</select></label>
        <label><span>显示名称</span><input value={displayName} onChange={(e) => setDisplayName(e.target.value)} /></label>
        <label className="model-field"><span>型号（可选）</span>
          <span className="model-input">
            <input list="fotile-appliance-model-options" value={model} onChange={(e) => setModel(e.target.value)} placeholder={modelChoices.length ? "选热门型号或手动填写" : "手动填写真实型号"} />
            {pickedModel && <img src={pickedModel.image} alt="" loading="lazy" />}
          </span>
          <datalist id="fotile-appliance-model-options">{modelChoices.map(row => <option value={row.model} key={row.model}>{row.description}</option>)}</datalist>
        </label>
        <button disabled={!!busy || !displayName.trim()}>加入我的厨房</button>
        <p className="appliance-model-note">{modelChoices.length ? `方太${applianceCategories[category]}热门型号：${modelChoices.map(row => row.model).join("、")}，可在型号框内直接选中，也可以手动填写自己的型号。` : "该品类暂无内置型号，请手动填写真实型号。"}</p>
      </form>
      <section className="appliance-grid">{items.map((item) => {
        const photo = appliancePhoto(item.category, item.model);
        const description = findApplianceModel(item.category, item.model)?.description;
        return <article className="product-card appliance-card" key={item.id}>
          <span className="appliance-photo">{photo ? <img src={photo} alt={`${item.display_name}产品图`} loading="lazy" /> : <CookingPot />}</span>
          <div><small>{item.brand} · {applianceCategories[item.category] || item.category}</small><h2>{item.display_name}</h2><p>{item.model || "未记录具体型号"}</p>{description && <p className="appliance-model-desc">{description}</p>}</div>
          <em>{item.status==="AVAILABLE"?"可用":"已停用"}</em>
          <footer>菜谱适配建议<button className="remove-device" disabled={!!busy} onClick={()=>remove(item)} aria-label={"移除"+item.display_name}><Trash2/>移除设备</button></footer>
        </article>;
      })}{!items.length && <div className="product-card kitchen-empty"><CookingPot /><p>还没有记录厨房设备</p></div>}</section>
    </>}
  </div>;
}

export function PlanPage({ openPlan, onNewChat }: { openPlan: (id: string) => void; onNewChat: () => void }) {
  const mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  const [days, setDays] = useState<3 | 7>(3);
  const [query, setQuery] = useState("家常、营养均衡，工作日不要太复杂"),
    [start, setStart] = useState(() => {
      const today = new Date();
      return [today.getFullYear(), String(today.getMonth() + 1).padStart(2, "0"), String(today.getDate()).padStart(2, "0")].join("-");
    });
  const [loading, setLoading] = useState(false),
    [scenarios, setScenarios] = useState<any[]>([]),
    [scenarioCode, setScenarioCode] = useState(""),
    [message, setMessage] = useState("");
  useEffect(() => {
    api<any>("/api/v1/scenarios")
      .then((value) => setScenarios(value.items || []))
      .catch(() => setScenarios([]));
  }, []);

  const generate = async () => {
    const selectedDays = days;
    setLoading(true);
    setMessage("");
    try {
      const created = await api<any>("/api/v1/plans", {
        method: "POST",
        body: JSON.stringify({
          days: selectedDays,
          start_date: start,
          query,
          scenario_code: scenarioCode || null,
        }),
      });
      if (mounted.current) openPlan(created.id);
    } catch (reason) {
      setMessage(reason instanceof Error ? reason.message : "生成失败");
    } finally {
      setLoading(false);
    }
  };
  return <div className="product-page">
    <PageIntro title="膳食计划" text="选择周期和开始日期，为每天的早、中、晚餐生成安排。" action={
          <div className="plan-heading-actions">
            <button type="button" className="new-planning-chat" onClick={onNewChat}><MessageSquarePlus aria-hidden="true"/>开启新对话</button>
            <div className="period-switch" role="tablist" aria-label="计划周期">
              {([3, 7] as const).map((value) => (
                <button
                  key={value}
                  type="button"
                  role="tab"
                  disabled={loading}
                  aria-selected={days === value}
                  className={days === value ? "active" : ""}
                  onClick={() => {
                    setDays(value);
                    setMessage("");
                  }}
                >
                  {value} 日计划
                </button>
              ))}
            </div>
          </div>
    }/>
      <form className="plan-builder meal-plan-form product-card" onSubmit={e => { e.preventDefault(); if (!loading && query.trim() && start) generate(); }}>
        <label>
          <span>从哪天开始</span>
          <input
            type="date" disabled={loading}
            value={start}
            onChange={(e) => setStart(e.target.value)}
          />
        </label>
        <label className="plan-scenario">
          <span>膳食场景</span>
          <span className="plan-select-wrap">
            <select value={scenarioCode} disabled={loading} onChange={e => setScenarioCode(e.target.value)}>
              <option value="">不指定（按档案）</option>
              {scenarios.map(item => <option value={item.code} key={item.code}>{item.name}</option>)}
            </select>
            <ChevronDown aria-hidden="true" />
          </span>
        </label>
        <label className="plan-query">
          <span>这几天怎么吃</span>
          <input
            value={query}
            disabled={loading}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="说说口味、时间和场景"
          />
        </label>
        <button type="submit" disabled={loading || !query.trim() || !start}>
          {loading ? <LoaderCircle className="spin" /> : <ChefHat />}
          {loading ? "正在统筹" : "生成计划"}
        </button>
      </form>
    {message && <div className="gentle-message" role="status">{message}</div>}
    {loading && <Loading text={`正在统筹未来 ${days} 天`}/>}
  </div>;
}

export function PlanDetailPage({id, openPlan, back, onRecipe, openShopping}: {
  id: string; openPlan: (id:string)=>void; back: ()=>void; onRecipe: (id:string)=>void; openShopping:(id:string)=>void;
}) {
  const [plan, setPlan] = useState<any>(null), [message,setMessage]=useState(""), [busy,setBusy]=useState(false);
  useEffect(()=>{
    let active=true;
    api(`/api/v1/plans/${id}`).then(data=>{if(active)setPlan(data);}).catch(reason=>{if(active)setMessage(reason.message);});
    return ()=>{active=false;};
  },[id]);
  const act = async (action: "replace" | "copy" | "regenerate" | "shopping" | "delete", meal?: any) => {
    if (busy || !plan) return;
    if (action==="delete" && !window.confirm("删除这份方案？已生成的购物清单会保留。")) return;
    setBusy(true);setMessage("");
    const path = `/api/v1/plans/${id}`;
    try {
      if(action==="replace"){
        setPlan(await api(path + "/meals/" + meal.id + "/replace", {method:"POST", body:JSON.stringify({
          days:1, start_date:meal.date, query:(plan.constraints?.query || "家常营养均衡") + "，更换这一餐",
        })}));
        setMessage(meal.date + "的" + meal.meal_type + "已更新");
      } else if(action==="shopping") {
        const list=await api("/api/v1/shopping-list",{method:"POST",body:JSON.stringify({plan_id:id,title:plan.title+"采购清单"})});
        openShopping(list.id);
      } else if(action==="delete") {
        await api(path,{method:"DELETE"});back();
      } else {
        const created=await api(path + "/" + action,{method:"POST"});openPlan(created.id);
      }
    } catch (reason) {setMessage(reason instanceof Error ? reason.message : "方案操作失败");}
    finally {setBusy(false);}
  };
  const grouped = useMemo(()=> {
    const groups: Record<string,any[]> = {};
    for(const meal of sortMeals(plan?.meals || [])) (groups[meal.date] ||= []).push(meal);
    return Object.entries(groups);
  },[plan]);
  return <div className="product-page">
    <div><button className="outline-action" onClick={back}>← 返回我的方案</button></div>
    {message && <div className="gentle-message" role="status">{message}</div>}
    {plan ? <><PageIntro title={plan.title} text={plan.start_date+" 开始 · "+plan.days+" 天 · "+(plan.constraints?.query || "膳食安排")}/>
      {plan.constraints?.scenario?.name && <p className="gentle-message">{plan.constraints.scenario.name} · {plan.constraints.scenario_filter?.reason || "已应用所选场景"}</p>}
      <div className="plan-actions"><button disabled={busy} onClick={()=>act("shopping")}><ShoppingBasket/>生成购物清单</button>
        <button disabled={busy} onClick={()=>act("copy")}>复制这份计划</button><button disabled={busy} onClick={()=>act("regenerate")}>重新生成</button>
        <button disabled={busy} className="danger-action" onClick={()=>act("delete")}>删除这份方案</button></div>
        <div className="day-plan-list">
          {grouped.map(([day, meals]) => (
            <section className="day-plan product-card" key={day}>
              <header>
                <CalendarDays />
                <div>
                  <h2>{day}</h2>
                  <p>早餐、午餐和晚餐已统一考虑</p>
                </div>
              </header>
              {(meals as any[]).map((meal) => (
                <div
                  className="meal-row"
                  key={meal.id || `${day}-${meal.meal_type}`}
                >
                  <div className="meal-name">
                    <b>{meal.meal_type}</b>
                    <span>{meal.nutrition?.summary || "结构已检查"}</span>
                    <button disabled={busy} onClick={() => act("replace", meal)}>换这一餐</button>
                  </div>
                  <div><div className="mini-recipe-row">
                    {meal.menu.map((dish: MenuItem) => (
                      <button
                        key={dish.recipe_id}
                        onClick={() => onRecipe(dish.recipe_id)}
                      >
                        <img
                          src={dish.image?.thumbnail_url || dish.image?.url || recipePlaceholder}
                          onError={showRecipePlaceholder}
                          alt=""
                          loading="lazy"
                        />
                        <span>
                          <b>{dish.name}</b>
                          <DishRequirements labels={dish.matched_requirements}/>
                          <small>
                            {dish.estimated_minutes} 分钟 ·{" "}
                            {dish.ingredient_readiness?.summary}
                          </small>
                        </span>
                      </button>
                    ))}
                  </div><MealIntake plan={meal.nutrition?.intake_plan}/></div>
                </div>
              ))}
            </section>
          ))}
        </div>
    </> : !message && <Loading text="正在打开方案详情"/>}
  </div>;
}

/** 右侧清单每页条数：清单常有上百项，分页避免无限拉长页面 */
const SHOPPING_PAGE_SIZE = 10;

export function ShoppingPage({initialId, onSelect}: {initialId?:string; onSelect:(id:string)=>void}) {
  const [lists, setLists] = useState<any[]>([]),
    [active, setActive] = useState<any>(null),
    [loading, setLoading] = useState(true);
  const [customName, setCustomName] = useState(""),
    [customQuantity, setCustomQuantity] = useState(""),
    [message, setMessage] = useState("");
  const [busy,setBusy]=useState(false), [newTitle,setNewTitle]=useState("");
  const [page,setPage]=useState(1);
  const [loadError, setLoadError] = useState(""), [attempt, setAttempt] = useState(0);
  const activeId=active?.id;
  const load = async (preferredId?:string) => {
    const values=await api<any[]>("/api/v1/shopping-list");
    setLists(values);
    const next=values.find(item=>item.id===preferredId) || values[0];
    if(preferredId && next?.id!==preferredId)setMessage("原清单已移除");
    setActive(next ? await api("/api/v1/shopping-list/"+next.id) : null);
  };
  useEffect(()=>{
    setLoading(true);
    setLoadError("");
    load(initialId).catch(reason=>setLoadError(reason.message || "购物清单加载失败")).finally(()=>setLoading(false));
  },[initialId, attempt]);
  const perform = async (work:()=>Promise<void>) => {
    if(busy)return;
    setBusy(true);setMessage("");
    try {await work();} catch(reason){setMessage(reason instanceof Error ? reason.message : "采购清单更新失败");}
    finally{setBusy(false);}
  };
  const itemsPath="/api/v1/shopping-list/"+activeId+"/items";
  const updateItem=(id:string, values:Record<string,unknown>)=>perform(async()=>{
    setActive(await api(itemsPath+"/"+id,{method:"PATCH",body:JSON.stringify(values)}));
  });
  const remove=(item:any)=>perform(async()=>{
    await api(itemsPath+"/"+item.id,{method:"DELETE"}); await load(activeId);
  });
  const removeList = (list:any) => {
    if(window.confirm("删除“"+list.title+"”及其中的采购项目？")) void perform(async()=>{
      await api("/api/v1/shopping-list/"+list.id,{method:"DELETE"});
      if(initialId===list.id) onSelect("");
      else {await load(activeId===list.id ? undefined : activeId);setMessage("购物清单已删除");}
    });
  };
  const addCustom=(event:React.FormEvent)=>{
    event.preventDefault();if(!customName.trim() || !active)return;
    void perform(async()=>{
      const next=await api<any>(itemsPath,{method:"POST",body:JSON.stringify({ingredient_name:customName.trim(),quantity_text:customQuantity.trim()||null})});
      setActive(next);
      // 新食材排在待采购区末尾，翻到它所在的那一页，避免"加了却看不到"
      const pendingRows:any[]=[...(next?.items || [])].filter(row=>!row.already_owned);
      if (pendingRows.length) setPage(Math.floor((pendingRows.length - 1) / SHOPPING_PAGE_SIZE) + 1);
      setCustomName("");setCustomQuantity("");
    });
  };
  const createList=(event:React.FormEvent)=>{
    event.preventDefault();if(!newTitle.trim())return;
    void perform(async()=>{
      const created=await api("/api/v1/shopping-list",{method:"POST",body:JSON.stringify({manual:true,title:newTitle.trim()})});
      setNewTitle("");onSelect(created.id);
    });
  };
  const stock=()=>perform(async()=>{
    const result=await api("/api/v1/shopping-list/"+activeId+"/stock",{method:"POST"});
    await load(activeId);setMessage(result.stocked+" 项食材已放入冰箱");
  });
  const allItems:any[]=[...(active?.items || [])].sort((a,b)=>Number(a.already_owned)-Number(b.already_owned));
  const pageCount = Math.max(1, Math.ceil(allItems.length / SHOPPING_PAGE_SIZE));
  const currentPage = Math.min(page, pageCount);
  const items = allItems.slice((currentPage - 1) * SHOPPING_PAGE_SIZE, currentPage * SHOPPING_PAGE_SIZE);
  useEffect(() => { setPage(1); }, [activeId]);
  useEffect(() => { if (page > pageCount) setPage(pageCount); }, [page, pageCount]);
  const bought=allItems.filter(item=>item.checked && !item.already_owned).length;
  const pending=allItems.filter(item=>!item.already_owned&&!item.checked).length;
  if (loading) return <Loading text="正在整理购物清单" />;
  if (loadError) return <LoadError message={loadError} retry={() => setAttempt(n => n + 1)}/>;
  return (
    <div className="product-page">
      <PageIntro
        title="购物清单"
        text="从膳食方案生成清单，也可以自行创建。勾选已购食材后即可入库。"
      />
      {message && <div className="gentle-message" role="status">{message}</div>}
      <form className="pantry-create product-card" onSubmit={createList}><label>新清单名称<input value={newTitle} maxLength={160} onChange={e=>setNewTitle(e.target.value)} placeholder="例如：周末采购"/></label><button className="outline-action" disabled={busy||!newTitle.trim()}><Plus/>创建清单</button></form>
      {!lists.length ? (
        <Empty text="还没有购物清单，可以在上方创建第一份清单" />
      ) : (
        <div className="shopping-layout">
          <aside className="shopping-index product-card">
            {lists.map((list) => (
              <div
                className={`shopping-index-row ${active?.id === list.id ? "active" : ""}`}
                key={list.id}
              >
                <button className="shopping-index-main" aria-current={active?.id === list.id ? "true" : undefined} disabled={busy} onClick={() => onSelect(list.id)}>
                  <ShoppingBasket />
                  <span>
                    <b>{list.title}</b>
                    <small>{list.created_at.slice(0, 10)}</small>
                  </span>
                </button>
                <button
                  className="shopping-list-delete"
                  disabled={busy}
                  onClick={() => removeList(list)}
                  aria-label={`删除购物清单${list.title}`}
                  title="删除清单"
                >
                  <Trash2 />
                </button>
              </div>
            ))}
          </aside>
          <section className="shopping-sheet product-card">
            <h2>{active?.title}</h2>
            <div className="stock-summary"><span>待采购 {pending} 项 · 已购待入库 {bought} 项</span><button className="outline-action" disabled={busy||!bought} onClick={stock}><Refrigerator/>已购入库</button></div>
            <form className="shopping-add" onSubmit={addCustom}>
              <input
                value={customName}
                aria-label="添加食材名称"
                onChange={(event) => setCustomName(event.target.value)}
                placeholder="临时添加一种食材"
              />
              <input
                value={customQuantity}
                aria-label="添加食材数量"
                onChange={(event) => setCustomQuantity(event.target.value)}
                placeholder="数量（可选）"
              />
              <button disabled={busy||!customName.trim()}>
                <Plus />
                添加
              </button>
            </form>
            {items.map((item: any) => (
              <div
                className={`shopping-item ${item.checked||item.already_owned ? "checked" : ""}`}
                key={item.id}
              >
                <button
                  className="check-box"
                  disabled={busy||item.already_owned} aria-pressed={item.checked||item.already_owned} onClick={() => updateItem(item.id,{checked:!item.checked})}
                  aria-label={(item.already_owned ? "冰箱已有" : item.checked ? "取消已购" : "标记已购")+item.ingredient_name}
                >
                  {(item.checked||item.already_owned) && <Check />}
                </button>
                <span>
                  <b>{item.ingredient_name}</b>
                  <small>{item.already_owned ? "冰箱已有" : item.checked ? "已购待入库" : "需要采购"}</small>
                </span>
                <input
                  className="shopping-quantity"
                  aria-label={item.ingredient_name+"的采购数量"} disabled={busy || item.already_owned} defaultValue={item.quantity_text || ""}
                  onBlur={e=>{if(e.target.value!==(item.quantity_text||""))void updateItem(item.id,{quantity_text:e.target.value});}}
                  placeholder="填写数量"
                />
                <button
                  disabled={busy}
                  onClick={() => remove(item)}
                  aria-label={`删除${item.ingredient_name}`}
                >
                  <Trash2 />
                </button>
              </div>
            ))}
            {pageCount > 1 && (
              <div className="shopping-pager">
                <span>第 {currentPage} / {pageCount} 页 · 共 {allItems.length} 项</span>
                <div>
                  <button type="button" disabled={busy || currentPage === 1} onClick={() => setPage(currentPage - 1)}>上一页</button>
                  <button type="button" disabled={busy || currentPage === pageCount} onClick={() => setPage(currentPage + 1)}>下一页</button>
                </div>
              </div>
            )}
          </section>
        </div>
      )}
    </div>
  );
}

export function SavedPlansPage({open}: {open: (id:string)=>void}) {
  const [plans, setPlans] = useState<any[]>([]),
    [conversations, setConversations] = useState<any[]>([]),
    [message, setMessage] = useState("");
  const [loading, setLoading] = useState(true), [error, setError] = useState(""), [attempt, setAttempt] = useState(0);
  const load = () =>
    Promise.all([
      api<any[]>("/api/v1/plans"),
      api<any[]>("/api/v1/me/conversations"),
    ]).then(([planItems, conversationItems]) => {
      setPlans(planItems);
      setConversations(conversationItems);
    });
  useEffect(() => {
    setLoading(true);
    setError("");
    void load().catch(reason=>setError(reason.message || "方案加载失败")).finally(()=>setLoading(false));
  }, [attempt]);
  const removePlan = async (plan: any) => {
    if (!window.confirm(`确定删除“${plan.title}”吗？已生成的购物清单会继续保留。`)) return;
    setMessage("");
    try {
      await api(`/api/v1/plans/${plan.id}`, { method: "DELETE" });
      await load();
      setMessage("方案已删除");
    } catch (reason) {
      setMessage(reason instanceof Error ? reason.message : "删除失败");
    }
  };
  return (
    <div className="product-page">
      <PageIntro
        title="我的方案"
        text="保存过的单餐、多日计划都只属于你的账号。"
      />
      {message && <div className="gentle-message" role="status">{message}</div>}
      {loading ? <Loading text="正在整理我的方案"/> : error ? <LoadError message={error} retry={() => setAttempt(n => n + 1)}/> : <>{plans.length ? (
        <div className="saved-plan-grid">
          {plans.map((plan) => (
            <article className="saved-plan product-card" key={plan.id}>
              <button className="saved-plan-open" onClick={() => open(plan.id)}>
                <CalendarDays />
                <span>
                  <b>{plan.title}</b>
                  <small>
                    {plan.start_date} · {plan.days} 天
                  </small>
                </span>
                <ArrowRight />
              </button>
              <button
                className="saved-plan-delete"
                onClick={() => removePlan(plan)}
                aria-label={`删除方案${plan.title}`}
                title="删除方案"
              >
                <Trash2 />
              </button>
            </article>
          ))}
        </div>
      ) : (
        <Empty text="还没有保存过的方案" />
      )}
      <section className="conversation-history product-card">
        <h2>最近对话</h2>
        <p>这里只显示当前账号发起的膳食规划对话。</p>
        {conversations.length ? conversations.map((item) => (
          <article key={item.conversation_id}>
            <div>
              <b>{item.title}</b>
              <small>{item.turn_count} 轮对话 · {new Date(item.updated_at).toLocaleString("zh-CN")}</small>
            </div>
            <span>{item.last_message}</span>
          </article>
        )) : <Empty text="还没有对话记录" />}
      </section></>}
    </div>
  );
}

export function FavoritesPage({
  onRecipe, revision,
}: {
  revision:number; onRecipe: (recipeId: string) => void;
}) {
  const { data: recipes, error, reload } = useUserResource<MenuItem[]>("/api/v1/me/favorites", revision);
  if (error) return <LoadError message={error} retry={reload}/>;
  if (recipes === null) return <Loading text="正在读取收藏菜谱" />;
  return (
    <div className="product-page">
      <PageIntro
        title="我的收藏"
        text="收藏的菜谱只对你的账号可见，可随时打开查看食材、步骤与适配说明。"
      />
      {recipes.length ? (
        <div className="recipe-grid favorite-grid">
          {recipes.map((recipe, index) => (
            <article
              className="library-card glass"
              key={recipe.recipe_id}
              style={{ "--delay": `${index * 35}ms` } as React.CSSProperties}
            >
              <div
                className={`dish-visual${recipe.image?.url ? " recipe-photo" : ""}`}
                style={
                  {
                    "--tone": ["#164d40", "#6a4228", "#305b3c", "#4f695d"][
                      index % 4
                    ],
                  } as React.CSSProperties
                }
              >
                {recipe.image?.url ? (
                  <img src={recipe.image.thumbnail_url || recipe.image.url} alt="" loading="lazy" decoding="async" onError={showRecipePlaceholder}/>
                ) : (
                  <span className="plate" />
                )}
                {recipe.image?.kind === "illustration" && <span className="recipe-image-label">成品示意图</span>}
                {Number(recipe.total_time || recipe.estimated_minutes) > 0 && <em><Clock3 aria-hidden="true"/>{recipe.total_time || recipe.estimated_minutes} 分钟</em>}
              </div>
              <div className="library-body">
                <h2>{recipe.name}</h2>
                <p>
                  {(recipe.ingredients || [])
                    .map(
                      (item: any) =>
                        item.name || item.canonical_name || item,
                    )
                    .join("、")}
                </p>
                <footer>
                  <b>
                    {recipe.ingredient_readiness?.summary || "查看适配详情"}
                  </b>
                  <button onClick={() => onRecipe(recipe.recipe_id)}>
                    查看详情<ChevronRight aria-hidden="true"/>
                  </button>
                </footer>
              </div>
            </article>
          ))}
        </div>
      ) : (
        <Empty text="还没有收藏菜谱，打开菜谱详情即可收藏" />
      )}
    </div>
  );
}

export function MyProfilePage() {
  const { data: profile, error, reload } = useUserResource<Record<string, any>>("/api/v1/me/profile");
  const [saving, setSaving] = useState(false);
  const [currentPassword, setCurrentPassword] = useState(""),
    [newPassword, setNewPassword] = useState(""),
    [message, setMessage] = useState("");
  if (error) return <LoadError message={error} retry={reload}/>;
  if (!profile) return <Loading text="正在读取健康档案" />;
  const fields = [
    ["性别", profile.性别 || "未记录"],
    ["年龄", profile.年龄 != null ? `${profile.年龄} 岁` : "未记录"],
    ["身体质量指数", profile.BMI ?? "未记录"],
    ["劳动强度", profile.劳动强度 || "未记录"],
    ["健康状态", (profile.特殊人群 || []).join("、") || "普通健康"],
    ["过敏食材", (profile.过敏食材 || []).join("、") || "无"],
    ["健康目标", (profile.健康需求 || []).join("、") || "均衡饮食"],
    ["口味偏好", profile.口味偏好 || "家常"],
  ];
  const changePassword = async (event: React.FormEvent) => {
    event.preventDefault();
    if (saving) return;
    setSaving(true);
    setMessage("");
    try {
      const result = await api<any>("/api/v1/me/password", {
        method: "POST",
        body: JSON.stringify({
          current_password: currentPassword,
          new_password: newPassword,
        }),
      });
      setMessage(result.message);
      clearSession();
      setTimeout(() => location.reload(), 900);
    } catch (reason) {
      setMessage(reason instanceof Error ? reason.message : "密码修改失败");
      setSaving(false);
    }
  };
  return (
    <div className="product-page">
      <PageIntro
        title="个人健康档案"
        text="这些信息只用于你的膳食安全校验和推荐，不会展示给其他普通用户。"
      />
      <article className="profile-detail-card product-card">
        <CircleUserRound />
        <div>
          <h2>我的档案</h2>
          <p>档案编号 {profile.id}</p>
        </div>
        <dl>
          {fields.map(([label, value]) => (
            <div key={String(label)}>
              <dt>{label}</dt>
              <dd>{String(value)}</dd>
            </div>
          ))}
        </dl>
      </article>
      <form className="password-card product-card" onSubmit={changePassword}>
        <div>
          <KeyRound />
          <span>
            <h2>修改登录密码</h2>
            <p>更新后所有已登录设备会退出。</p>
          </span>
        </div>
        <label>
          <span>当前密码</span>
          <input
            type="password"
            autoComplete="current-password"
            value={currentPassword}
            onChange={(event) => setCurrentPassword(event.target.value)}
          />
        </label>
        <label>
          <span>新密码</span>
          <input
            type="password"
            minLength={10}
            autoComplete="new-password"
            value={newPassword}
            onChange={(event) => setNewPassword(event.target.value)}
            placeholder="至少 10 个字符"
          />
        </label>
        <button disabled={saving || !currentPassword || newPassword.length < 10}>
          <Save />
          更新密码
        </button>
        {message && <p role="status">{message}</p>}
      </form>
    </div>
  );
}

export { AdminDashboardPage } from "./AdminDashboard";

export function AdminHealthRulesPage() {
  const [items, setItems] = useState<any[]>([]),
    [loading, setLoading] = useState(true),
    [message, setMessage] = useState("");
  const load = () => {
    setLoading(true);
    api<any>("/api/v1/admin/health-rules")
      .then((value) => setItems(value.items || []))
      .catch((reason) => {
        const detail = reason instanceof Error ? reason.message : "规则读取失败";
        setMessage(/not found|404/i.test(detail)
          ? "当前后端仍是旧版本，尚未加载健康规则接口。请先一键停止，再重新一键启动。"
          : detail);
      })
      .finally(() => setLoading(false));
  };
  useEffect(load, []);
  const update = async (item: any, values: Record<string, any>) => {
    setMessage("");
    try {
      const updated = await api<any>(`/api/v1/admin/health-rules/${item.id}`, {
        method: "PATCH", body: JSON.stringify(values),
      });
      setItems((current) => current.map((row) => row.id === item.id ? updated : row));
      setMessage("健康规则状态已更新，并写入管理员审计日志。 ");
    } catch (reason) { setMessage(reason instanceof Error ? reason.message : "更新失败"); }
  };
  if (loading) return <Loading text="正在读取已审核健康知识" />;
  return <div className="product-page admin-page health-rule-admin">
    <PageIntro title="健康知识规则" text="只有已审核且启用的规则会进入膳食决策；此处不展示任何个人体检报告。" />
    {message && <p className="inline-feedback">{message}</p>}
    <div className="health-rule-list">{!items.length && !message && <Empty text="暂无健康规则" />}{items.map((item) => <article className="product-card" key={item.id}>
      <header><div><span>{item.metric_code || item.goal_code || "通用规则"}</span><h2>{item.title}</h2></div><em className={item.active && item.review_status === "APPROVED" ? "enabled" : "disabled"}>{item.active ? "已启用" : "已停用"}</em></header>
      <p>{item.applicable_population || "未填写适用人群"}</p>
      <dl><div><dt>来源机构</dt><dd>{item.source_organization}</dd></div><div><dt>来源文件</dt><dd>{item.source_document}</dd></div><div><dt>版本</dt><dd>{item.source_version || "—"}</dd></div><div><dt>优先级</dt><dd>{item.priority}</dd></div></dl>
      <footer>{item.source_url && <a href={item.source_url} target="_blank" rel="noreferrer">查看依据</a>}<select aria-label={`${item.title}审核状态`} value={item.review_status} onChange={(event) => update(item, { review_status: event.target.value })}><option value="PENDING">待审核</option><option value="APPROVED">已审核</option><option value="REJECTED">已驳回</option></select><button onClick={() => update(item, { active: !item.active })}>{item.active ? "停用" : "启用"}</button></footer>
    </article>)}</div>
  </div>;
}

function useAdminTable(resource: string, limit: number) {
  const [page, setPage] = useState(0);
  const [filter, setFilter] = useState("");
  const [revision, setRevision] = useState(0);
  const [result, setResult] = useState<{
    key: string; items: any[]; total: number; error: string;
  }>();
  const url = `/api/v1/admin/${resource}?offset=${page * limit}&limit=${limit}&q=${encodeURIComponent(filter)}`;
  const key = `${url}#${revision}`;
  useEffect(() => {
    const controller = new AbortController();
    api<{items: any[]; total: number}>(url, { signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) setResult({ ...data, key, error: "" }); })
      .catch(reason => {
        if (!controller.signal.aborted) setResult({ key, items: [], total: 0,
          error: reason instanceof Error ? reason.message : "数据读取失败" });
      });
    return () => controller.abort();
  }, [url, key]);
  const load = () => setRevision(value => value + 1);
  const search = (value: string) => {
    setFilter(value.trim());
    setPage(0);
    load();
  };
  const loading = result?.key !== key;
  return { data: loading || !result ? {items: [], total: 0, error: ""} : result,
    page, setPage, load, search, loading, limit };
}

function AdminTableNote({loading, error, empty, retry}: {
  loading: boolean; error: string; empty: string; retry: () => void;
}) {
  return <div className="admin-table-note" role="status">
    {loading ? "正在读取…" : error || empty}
    {error && <button className="outline-action" onClick={retry}>重试</button>}
  </div>;
}

function AdminPagination({page, setPage, total, limit, unit}: {
  page: number; setPage: (page: number) => void; total: number; limit: number; unit: string;
}) {
  return <footer className="table-pages">
    <button disabled={page === 0} onClick={() => setPage(page - 1)}>上一页</button>
    <span>第 {page + 1} 页 · 共 {total} {unit}</span>
    <button disabled={(page + 1) * limit >= total} onClick={() => setPage(page + 1)}>下一页</button>
  </footer>;
}

export function AdminUsersPage() {
  const { data, page, setPage, search, load, loading, limit } = useAdminTable("users", 20);
  const [query, setQuery] = useState(""),
    [creating, setCreating] = useState(false),
    [resetting, setResetting] = useState<any>(null),
    [message, setMessage] = useState("");
  const [username, setUsername] = useState(""),
    [password, setPassword] = useState(""),
    [role, setRole] = useState("USER");
  const [newPassword, setNewPassword] = useState("");
  const [resetError, setResetError] = useState("");
  const resetDialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    if (!resetting) return;
    const dialog = resetDialog.current;
    const trigger = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    dialog?.showModal();
    document.body.classList.add("modal-open");
    return () => {
      dialog?.close();
      document.body.classList.remove("modal-open");
      trigger?.focus();
    };
  }, [resetting]);
  const toggle = async (item: any) => {
    try {
      await api(`/api/v1/admin/users/${item.id}`, {
        method: "PATCH",
        body: JSON.stringify({ status: item.status === "ACTIVE" ? "DISABLED" : "ACTIVE" }),
      });
      setMessage("账号状态已更新");
      load();
    } catch (reason) {
      setMessage(reason instanceof Error ? reason.message : "更新失败");
    }
  };
  const create = async (event: React.FormEvent) => {
    event.preventDefault();
    setMessage("");
    try {
      await api("/api/v1/admin/users", {
        method: "POST",
        body: JSON.stringify({
          username,
          password,
          role,
        }),
      });
      setUsername("");
      setPassword("");
      setCreating(false);
      setMessage("账号已创建");
      load();
    } catch (reason) {
      setMessage(reason instanceof Error ? reason.message : "创建失败");
    }
  };
  const resetPassword = async (event: React.FormEvent) => {
    event.preventDefault();
    try {
      await api(`/api/v1/admin/users/${resetting.id}/reset-password`, {
        method: "POST",
        body: JSON.stringify({ new_password: newPassword }),
      });
      setMessage(`已重置 ${resetting.username} 的密码`);
      setNewPassword("");
      setResetting(null);
    } catch (reason) {
      setResetError(reason instanceof Error ? reason.message : "重置失败");
    }
  };
  return (
    <div className="product-page admin-page">
      <PageIntro
        title="用户管理"
        text="账号权限由后端校验，停用后现有会话也无法继续访问。"
        action={
          <button
            className="outline-action"
            aria-expanded={creating}
            onClick={() => setCreating(!creating)}
          >
            <Plus />
            {creating ? "收起表单" : "新建账号"}
          </button>
        }
      />
      {message && <div className="gentle-message">{message}</div>}
      {creating && (
        <form className="account-create product-card" onSubmit={create}>
          <label>
            <span>账号</span>
            <input
              value={username}
              onChange={(event) => setUsername(event.target.value)}
            />
          </label>
          <label>
            <span>初始密码</span>
            <input
              type="password"
              minLength={10}
              value={password}
              onChange={(event) => setPassword(event.target.value)}
            />
          </label>
          <label>
            <span>角色</span>
            <select
              value={role}
              onChange={(event) => setRole(event.target.value)}
            >
              <option value="USER">普通用户</option>
              <option value="ADMIN">管理员</option>
            </select>
          </label>
          <button disabled={username.length < 3 || password.length < 10}>
            <Plus />
            创建
          </button>
        </form>
      )}
      <form className="admin-toolbar product-card" onSubmit={event => { event.preventDefault(); search(query); }}>
        <label>
          <Search />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            aria-label="搜索账号"
            placeholder="搜索账号"
          />
        </label>
        <button>搜索</button>
      </form>
      <div className="admin-table users-admin product-card">
        <div className="admin-table-head">
          <span>账号</span>
          <span>角色</span>
          <span>创建日期</span>
          <span>状态</span>
          <span>操作</span>
        </div>
        {data.items.map((item: any) => (
          <div className="admin-table-row" key={item.id}>
            <b>{item.username}</b>
            <span>{item.role === "ADMIN" ? "管理员" : "普通用户"}</span>
            <span>{item.created_at.slice(0, 10)}</span>
            <em className={item.status === "ACTIVE" ? "good" : "muted"}>
              {item.status === "ACTIVE" ? "正常" : "已停用"}
            </em>
            <div className="table-actions">
              {item.role === "ADMIN" && <button
                onClick={() => {
                  setResetting(item);
                  setNewPassword("");
                  setResetError("");
                }}
              >
                重置密码
              </button>}
              <button onClick={() => toggle(item)}>
                {item.status === "ACTIVE" ? "停用" : "启用"}
              </button>
            </div>
          </div>
        ))}
        {!data.items.length && <AdminTableNote loading={loading} error={data.error} empty="没有找到匹配的账号" retry={load} />}
        {!loading && !data.error && <AdminPagination {...{page, setPage, limit}} total={data.total} unit="个账号" />}
      </div>
      {resetting && createPortal(
        <dialog ref={resetDialog}
          aria-labelledby="password-reset-title"
          onCancel={() => setResetting(null)}
          className="admin-password-dialog"
          onMouseDown={(event) =>
            event.target === event.currentTarget && setResetting(null)
          }
        >
          <form
            className="password-reset product-card"
            onSubmit={resetPassword}
          >
            <button
              type="button"
              className="modal-close"
              aria-label="关闭重置密码"
              onClick={() => setResetting(null)}
            >
              <X />
            </button>
            <KeyRound />
            <h2 id="password-reset-title">重置 {resetting.username} 的密码</h2>
            <p>保存后该账号的所有现有会话都会失效。</p>
            <input
              autoFocus
              type="password"
              minLength={10}
              autoComplete="new-password"
              aria-label="新密码"
              value={newPassword}
              onChange={(event) => setNewPassword(event.target.value)}
              placeholder="输入至少 10 个字符的新密码"
            />
            {resetError && <p className="form-error" role="alert">{resetError}</p>}
            <button disabled={newPassword.length < 10}>确认重置</button>
          </form>
        </dialog>, document.body,
      )}
    </div>
  );
}

export function AdminRecipesPage({
  onRecipe,
}: {
  onRecipe: (id: string) => void;
}) {
  const {data, page, setPage, search, load, loading, limit} = useAdminTable("recipes", 20);
  const [query, setQuery] = useState("");
  const [editing, setEditing] = useState<any>(null),
    [message, setMessage] = useState("");
  const editorRef = useRef<HTMLFormElement>(null);
  useEffect(() => {
    if (!editing) return;
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    document.body.classList.add("modal-open");
    const frame = requestAnimationFrame(() => editorRef.current?.querySelector<HTMLElement>("textarea, input, button")?.focus());
    return () => {
      cancelAnimationFrame(frame);
      document.body.classList.remove("modal-open");
      previousFocus?.focus();
    };
  }, [editing?.recipe_id]);
  const closeEditor = () => setEditing(null);
  const handleEditorKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (event.key === "Escape") {
      event.preventDefault(); closeEditor(); return;
    }
    if (event.key !== "Tab" || !editorRef.current) return;
    const controls = Array.from(editorRef.current.querySelectorAll<HTMLElement>(
      'button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
    ));
    if (!controls.length) return;
    const first = controls[0], last = controls[controls.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault(); last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault(); first.focus();
    }
  };
  const toggle = async (item: any) => {
    try {
      await api(`/api/v1/admin/recipes/${item.recipe_id}`, {
        method: "PATCH", body: JSON.stringify({ active: !item.active }),
      });
      setMessage("推荐状态已更新");
      load();
    } catch (reason) { setMessage(reason instanceof Error ? reason.message : "更新失败"); }
  };
  const refreshIndex = async () => {
    setMessage("正在刷新检索索引…");
    try {
      const result = await api<any>("/api/v1/admin/vector-index/refresh", { method: "POST" });
      setMessage(`检索索引已更新，共载入 ${result.documents} 道菜谱`);
    } catch (reason) {
      setMessage(reason instanceof Error ? reason.message : "索引刷新失败");
    }
  };
  const split = (value: string) =>
    value
      .split(/[、,，]/)
      .map((item) => item.trim())
      .filter(Boolean);
  const save = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!editing) return;
    const fields = [
      "meal_types",
      "cooking_methods",
      "nutrition_roles",
      "health_tags",
      "suitable_populations",
      "unsuitable_populations",
      "allergen_tags",
      "recommendation_tags",
    ];
    const body = { ...editing };
    fields.forEach((field) => (body[field] = split(String(body[field] || ""))));
    delete body.image;
    delete body.ingredients;
    delete body.ingredient_readiness;
    delete body.source;
    delete body.name;
    delete body.recipe_id;
    delete body.steps;
    delete body.steps_raw;
    setMessage("");
    try {
      await api(`/api/v1/admin/recipes/${editing.recipe_id}`, {
        method: "PATCH",
        body: JSON.stringify(body),
      });
      setMessage("菜谱扩展信息已保存");
      setEditing(null);
      load();
    } catch (reason) {
      setMessage(reason instanceof Error ? reason.message : "保存失败");
    }
  };
  const startEdit = (item: any) =>
    setEditing({
      ...item,
      meal_types: (item.meal_types || []).join("、"),
      cooking_methods: (item.cooking_methods || []).join("、"),
      nutrition_roles: (item.nutrition_roles || []).join("、"),
      health_tags: (item.health_tags || []).join("、"),
      suitable_populations: (item.suitable_populations || []).join("、"),
      unsuitable_populations: (item.unsuitable_populations || []).join("、"),
      allergen_tags: (item.allergen_tags || []).join("、"),
      recommendation_tags: (item.recommendation_tags || []).join("、"),
    });
  const imageUpload = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file || !editing) return;
    try {
      const contentBase64 = await fileToBase64(file);
      const value = await api<any>(`/api/v1/admin/recipes/${editing.recipe_id}/image`, {
        method: "POST",
        body: JSON.stringify({content_base64: contentBase64, content_type: file.type}),
      });
      setEditing((current: any) => current?.recipe_id === editing.recipe_id ? { ...current, image: value.image } : current);
      setMessage("菜谱图片已更新");
    } catch (reason) { setMessage(reason instanceof Error ? reason.message : "图片上传失败"); }
  };
  return (
    <div className="product-page admin-page">
      <PageIntro
        title="菜谱管理"
        text="查看来源记录，维护菜品介绍、营养标签和推荐状态。"
        action={
          <button className="outline-action" onClick={refreshIndex}>
            <Search />刷新检索索引
          </button>
        }
      />
      <form className="admin-toolbar product-card" onSubmit={event => { event.preventDefault(); search(query); }}>
        <label>
          <Search />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            aria-label="搜索菜名、食材或标签"
            placeholder="搜索菜名、食材或标签"
          />
        </label>
        <button>搜索</button>
      </form>
      {message && !editing && <div className="gentle-message" role="status">{message}</div>}
      <div className="admin-table recipes-admin product-card">
        <div className="admin-table-head">
          <span>菜谱</span>
          <span>来源</span>
          <span>审核</span>
          <span>推荐状态</span>
          <span>操作</span>
        </div>
        {data.items.map((item: any) => (
          <div className="admin-table-row" key={item.recipe_id}>
            <button
              className="recipe-admin-name"
              onClick={() => onRecipe(item.recipe_id)}
            >
              <img src={item.image?.thumbnail_url || item.image?.url} alt="" loading="lazy" onError={showRecipePlaceholder}/>
              <span>
                <b>{item.name}</b>
                <small>{item.estimated_minutes} 分钟</small>
              </span>
            </button>
            <span>
              原始数据第{" "}
              {item.source?.source_row || item.provenance?.source_row} 行
            </span>
            <span>
              {item.review_status === "APPROVED" ? "已审核" : "待审核"}
            </span>
            <em className={item.active ? "good" : "muted"}>
              {item.active ? "参与推荐" : "已停用"}
            </em>
            <div className="table-actions">
              <button onClick={() => { setMessage(""); startEdit(item); }}>编辑</button>
              <button onClick={() => toggle(item)}>
                {item.active ? "停用" : "启用"}
              </button>
            </div>
          </div>
        ))}
        {!data.items.length && <AdminTableNote loading={loading} error={data.error} empty="没有找到匹配的菜谱" retry={load} />}
        {!loading && !data.error && <AdminPagination {...{page, setPage, limit}} total={data.total} unit="道" />}
      </div>
      {editing && createPortal(
        <div
          className="editor-backdrop"
          role="dialog"
          aria-modal="true"
          aria-labelledby="recipe-editor-title"
          onKeyDown={handleEditorKeyDown}
          onMouseDown={(event) =>
            event.target === event.currentTarget && closeEditor()
          }
        >
          <form ref={editorRef} className="recipe-editor product-card" onSubmit={save}>
            <button
              type="button"
              className="modal-close"
              onClick={closeEditor}
              aria-label="关闭菜谱编辑"
            >
              <X />
            </button>
            <h2 id="recipe-editor-title">编辑 {editing.name}</h2>
            <div className="editor-photo">
              <img
                src={
                  editing.image?.url ||
                  "/assets/images/recipes/recipe-placeholder.svg"
                }
                alt=""
              />
              <label>
                <ImagePlus />
                上传本地图片
                <input
                  type="file"
                  accept="image/jpeg,image/png,image/webp"
                  onChange={imageUpload}
                />
              </label>
            </div>
            <div className="editor-fields">
              <label className="editor-wide">
                <span>菜品介绍</span>
                <textarea
                  value={editing.description || ""}
                  onChange={(event) =>
                    setEditing({ ...editing, description: event.target.value })
                  }
                />
              </label>
              {[
                ["cuisine", "菜系"],
                ["difficulty", "难度"],
                ["total_time", "总时间（分钟）"],
                ["meal_types", "适用餐次"],
                ["cooking_methods", "烹饪方式"],
                ["nutrition_roles", "营养角色"],
                ["health_tags", "健康标签"],
                ["suitable_populations", "适宜人群"],
                ["unsuitable_populations", "不适宜人群"],
                ["allergen_tags", "过敏原"],
                ["scene", "适用场景"],
                ["recommendation_tags", "推荐标签"],
              ].map(([field, label]) => (
                <label key={field}>
                  <span>{label}</span>
                  <input
                    value={editing[field] ?? ""}
                    onChange={(event) =>
                      setEditing({ ...editing, [field]: event.target.value })
                    }
                  />
                </label>
              ))}
            </div>
            {message && <p role="status" className="gentle-message">{message}</p>}
            <footer>
              <button type="button" onClick={closeEditor}>
                取消
              </button>
              <button>
                <Save />
                保存扩展信息
              </button>
            </footer>
          </form>
        </div>,
        document.body,
      )}

    </div>
  );
}

export function AdminLogsPage() {
  const {data, page, setPage, load, loading, limit} = useAdminTable("logs", 50);
  const actionLabels: Record<string, string> = {
    UPDATE_HEALTH_RULE: "更新健康规则",
    UPDATE_SCENARIO: "更新膳食场景",
    UPDATE_APPLIANCE: "更新厨电设备",
    CREATE_USER: "创建用户",
    RESET_USER_PASSWORD: "重置用户密码",
    UPDATE_USER: "修改用户",
    UPDATE_PROFILE: "修改健康档案",
    UPDATE_RECIPE_EXTENSION: "修改菜谱",
    UPLOAD_RECIPE_IMAGE: "上传菜谱图片",
    IMPORT_RECIPES: "导入菜谱",
    REVIEW_IMPORT_APPROVED: "通过导入审核",
    REVIEW_IMPORT_REJECTED: "拒绝导入审核",
    REFRESH_VECTOR_INDEX: "刷新检索索引",
    SYNC_NEO4J: "同步知识图谱",
  };
  const targetLabels: Record<string, string> = {
    user: "用户账号", user_account: "用户账号", recipe: "菜谱", appliance: "厨电设备", dietary_scenario: "膳食场景",
    profile: "健康档案", health_rule: "健康规则", vector_index: "检索索引", import_batch: "导入批次", knowledge_graph: "知识图谱",
  };
  return (
    <div className="product-page admin-page">
      <PageIntro
        title="系统操作日志"
        text="记录管理员执行的关键数据变更，便于审计和追溯。"
      />
      <div className="admin-table logs-admin product-card">
        <div className="admin-table-head">
          <span>时间</span>
          <span>管理员</span>
          <span>操作</span>
          <span>对象</span>
          <span>编号</span>
        </div>
        {data.items.map((item: any) => (
          <div className="admin-table-row" key={item.id}>
            <span data-label="时间">{new Date(item.created_at).toLocaleString("zh-CN")}</span>
            <b data-label="管理员">{item.admin_user_id}</b>
            <span data-label="操作">
              <Activity />
              {actionLabels[item.action] || item.action}
            </span>
            <span data-label="对象">{targetLabels[item.target_type] || item.target_type}</span>
            <span data-label="编号">{item.target_id || "—"}</span>
          </div>
        ))}
        {!data.items.length && <AdminTableNote loading={loading} error={data.error} empty="暂无操作日志" retry={load} />}
        {!loading && !data.error && <AdminPagination {...{page, setPage, limit}} total={data.total} unit="条" />}
      </div>
    </div>
  );
}

export function AdminScenariosPage() {
  const [items, setItems] = useState<any[]>([]),
    [loading, setLoading] = useState(true),
    [message, setMessage] = useState("");
  const load = () => {
    setLoading(true);
    api<any>("/api/v1/admin/scenarios")
      .then((value) => setItems(value.items || []))
      .catch((reason) => setMessage(reason instanceof Error ? reason.message : "场景读取失败"))
      .finally(() => setLoading(false));
  };
  useEffect(load, []);
  const update = async (item: any, values: Record<string, any>) => {
    setMessage("");
    try {
      const updated = await api<any>(`/api/v1/admin/scenarios/${item.id}`, {
        method: "PATCH",
        body: JSON.stringify(values),
      });
      setItems((current) => current.map((row) => (row.id === item.id ? updated : row)));
      setMessage(`「${updated.name}」已更新，并写入管理员审计日志。`);
    } catch (reason) {
      setMessage(reason instanceof Error ? reason.message : "更新失败");
    }
  };
  if (loading) return <Loading text="正在读取膳食场景" />;
  return (
    <div className="product-page admin-page">
      <PageIntro
        title="膳食场景"
        text="场景把孕期、术后、熬夜等阶段转成可执行的营养侧重与忌口提示；真正的过敏与忌口仍由硬约束校验最终把关。"
      />
      {message && <p className="inline-feedback">{message}</p>}
      <div className="health-rule-list">
        {items.map((item) => (
          <article className="product-card" key={item.id}>
            <header>
              <div>
                <span>{item.population}</span>
                <h2>{item.name}</h2>
              </div>
              <em className={item.active ? "enabled" : "disabled"}>
                {item.active ? "已启用" : "已停用"}
              </em>
            </header>
            <p>{item.summary || "未填写场景说明"}</p>
            <dl>
              <div>
                <dt>营养侧重</dt>
                <dd>{(item.focus || []).join("、") || "—"}</dd>
              </div>
              <div>
                <dt>优先食材</dt>
                <dd>{(item.prefer || []).join("、") || "—"}</dd>
              </div>
              <div>
                <dt>回避</dt>
                <dd>{(item.avoid || []).join("、") || "—"}</dd>
              </div>
              <div>
                <dt>优先级</dt>
                <dd>{item.priority}</dd>
              </div>
            </dl>
            <footer>
              {item.source_url ? <a href={item.source_url} target="_blank" rel="noreferrer">
                {item.source_document || "查看依据"}
              </a> : <span className="scenario-source">{item.source_document || "暂无来源说明"}</span>}
              <button onClick={() => update(item, { active: !item.active })}>
                {item.active ? "停用" : "启用"}
              </button>
            </footer>
          </article>
        ))}
      </div>
    </div>
  );
}

export function RecipeDetailModal({
  recipeId,
  close,
  openGraph, onFavoriteChange, openShopping,
}: {
  recipeId: string;
  close: () => void;
  onFavoriteChange?: ()=>void;
  openShopping?: (id:string)=>void;
  openGraph?: (name: string) => void;
}) {
  const [recipe, setRecipe] = useState<any>(null),
    [favorite, setFavorite] = useState(false),
    [actionMessage, setActionMessage] = useState(""),
    [applianceSuggestions, setApplianceSuggestions] = useState<any[] | null>(null);
  const dialogRef = useRef<HTMLDialogElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  const [detailError, setDetailError] = useState(""), [attempt, setAttempt] = useState(0);
  const personalView = Boolean(openShopping);
  useLayoutEffect(() => {
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const dialog = dialogRef.current;
    dialog?.showModal();
    closeButton.current?.focus({ preventScroll: true });
    return () => {
      dialog?.close();
      if (opener?.isConnected) opener.focus({ preventScroll: true });
    };
  }, []);
  useEffect(() => {
    let active = true;
    setDetailError("");
    api<any>(`/api/v1/recipes/${recipeId}/detail`)
      .then(value => { if (active) { setRecipe(value); setFavorite(Boolean(value.favorite)); } })
      .catch(reason => { if (active) setDetailError(reason instanceof Error ? reason.message : "菜谱详情加载失败"); });
    if (!personalView) return () => { active = false; };
    api<any[]>("/api/v1/households").then(async items => {
      const suggestions = items.length
        ? (await api(`/api/v1/households/${items[0].id}/recipes/${recipeId}/appliance-suggestions`)).suggestions
        : [];
      if (active) setApplianceSuggestions(suggestions || []);
    }).catch(() => { if (active) setApplianceSuggestions(null); });
    return () => { active = false; };
  }, [recipeId, attempt, personalView]);
  const [savingFavorite,setSavingFavorite]=useState(false);
  const toggleFavorite = async () => {
    if(savingFavorite) return;
    setSavingFavorite(true);
    try {
    const result = await api<any>(`/api/v1/recipes/${recipeId}/favorite`, {
      method: "POST",
    });
    setFavorite(result.favorite); onFavoriteChange?.();
    } catch(reason) {setActionMessage(reason instanceof Error ? reason.message : "收藏更新失败");}
    finally {setSavingFavorite(false);}
  };
  const [shoppingId,setShoppingId]=useState(""), [savingShopping,setSavingShopping]=useState(false);
  const addToShopping = async () => {
    if(savingShopping)return;
    setSavingShopping(true);
    try {
      const list = await api("/api/v1/shopping-list", {
        method: "POST",
        body: JSON.stringify({
          recipe_ids: [recipeId],
          title: `${recipe.name}采购清单`,
        }),
      });
      setShoppingId(list.id);setActionMessage("采购清单已生成");
    } catch (reason) {
      setActionMessage(reason instanceof Error ? reason.message : "加入购物清单失败");
    } finally {setSavingShopping(false);}
  };
  return (
    <dialog
      ref={dialogRef}
      className="recipe-modal-backdrop"
      aria-label="菜谱详情"
      onCancel={event => { event.preventDefault(); close(); }}
      onMouseDown={(event) => event.target === event.currentTarget && close()}
    >
      <article className="recipe-modal">
        <button
          className="modal-close"
          ref={closeButton}
          onClick={close}
          aria-label="关闭菜谱详情"
        >
          <X />
        </button>
        {detailError ? <LoadError message={detailError} retry={() => setAttempt(n => n + 1)} /> : !recipe ? (
          <Loading text="正在打开菜谱" />
        ) : (
          <>
            <div className="recipe-detail-cover">
              <img src={recipe.image?.url || recipePlaceholder} onError={showRecipePlaceholder} alt={`${recipe.name}配图`} />
              <div>
                <span>{recipe.difficulty}</span>
                <h1>{recipe.name}</h1>
                <p>{recipe.description}</p>
                <div>
                  {Number(recipe.estimated_minutes) > 0 && <b>
                    <Clock3 />
                    {recipe.estimated_minutes} 分钟
                  </b>}
                  <b>
                    <ChefHat />
                    {(recipe.cooking_methods || []).join("、") || "家常做法"}
                  </b>
                </div>
              </div>
            </div>
            <div className="recipe-detail-actions">
              <div>
                {personalView && <><button disabled={savingFavorite} aria-pressed={favorite} onClick={toggleFavorite}>
                  <Heart className={favorite ? "filled" : ""} />
                  {favorite ? "已收藏" : "收藏菜谱"}
                </button>
                <button disabled={savingShopping} onClick={shoppingId && openShopping ? ()=>openShopping(shoppingId) : addToShopping}>
                  <ShoppingBasket />{shoppingId && openShopping ? "查看购物清单" : "加入购物清单"}
                </button></>}
                {openGraph && <button onClick={() => openGraph(recipe.name)}><Network />查看关联图谱</button>}
              </div>
              <span role="status">{actionMessage || recipe.ingredient_readiness?.summary}</span>
            </div>
            {personalView && <section>
              <h2>为什么适合我</h2>
              <p>{recipe.recommendation_reason}</p>
            </section>}
            {applianceSuggestions && <section className="recipe-appliance-fit">
              <h2>适合我的厨房设备</h2>
              {applianceSuggestions.length ? (
                <div>{applianceSuggestions.map((item) => (
                  <article key={`${item.appliance_id}-${item.mode}`}>
                    <CookingPot />
                    <span><b>{item.display_name}</b><small>建议使用{item.mode}方式{item.duration_minutes ? ` · 菜谱记录约 ${item.duration_minutes} 分钟` : ""}</small></span>
                    <em>建议模式</em>
                  </article>
                ))}</div>
              ) : <p>当前家庭厨房中暂无与这道菜可靠匹配的设备记录。</p>}
              <small>仅提供设备适配建议，不会远程启动或设置厨电。</small>
            </section>}
            <section>
              <h2>所需食材</h2>
              <div className="ingredient-checks">
                {(personalView ? recipe.ingredient_readiness.required_ingredients : recipe.ingredients).map(
                  (name: string) => (
                    <span
                      className={
                        !personalView ? "" : recipe.ingredient_readiness.available_ingredients.includes(
                          name,
                        )
                          ? "available"
                          : "missing"
                      }
                      key={name}
                    >
                      {personalView && (recipe.ingredient_readiness.available_ingredients.includes(
                        name,
                      ) ? (
                        <Check />
                      ) : (
                        <ShoppingBasket />
                      ))}
                      {name}
                    </span>
                  ),
                )}
              </div>
            </section>
            <section>
              <h2>烹饪步骤</h2>
              <ol className="recipe-steps">
                {recipe.steps?.length ? recipe.steps.map((step: any, index: number) => (
                  <li key={step.number || index}>
                    <b>{index + 1}</b>
                    <span>{step.text}</span>
                  </li>
                )) : (
                  <li>
                    <span>{recipe.steps_raw || "原始菜谱未记录详细步骤"}</span>
                  </li>
                )}
              </ol>
            </section>
            <footer className="recipe-source">
              <ShieldCheck />
              <span>
                数据来源：{recipe.source?.name}{" "}
                {recipe.source?.source_row
                  ? `第 ${recipe.source.source_row} 行`
                  : ""}
                {recipe.image?.source && <small className="recipe-image-credit">
                  {recipe.image.source_url
                    ? <>配图来自 <a href={recipe.image.source_url} target="_blank" rel="noopener noreferrer">{recipe.image.source}{recipe.image.author ? ` · ${recipe.image.author}` : ""}</a></>
                    : recipe.image.source}
                </small>}
              </span>
            </footer>
          </>
        )}
      </article>
    </dialog>
  );
}
