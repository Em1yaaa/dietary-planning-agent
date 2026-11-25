import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  BarChart3,
  Building2,
  CalendarDays,
  Check,
  ChefHat,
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
  Network,
  PackageCheck,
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
  Upload,
  UsersRound,
  UserRoundCheck,
  X,
} from "lucide-react";
import { Account, api, clearSession, login, Session } from "../services/api";
import { createId } from "../utils/id";

type Go = (page: string) => void;
type MenuItem = Record<string, any>;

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

export function UserHome({ account, go }: { account: Account; go: Go }) {
  const [data, setData] = useState<Record<string, any> | null>(null);
  useEffect(() => {
    api("/api/v1/me/home")
      .then(setData)
      .catch(() => setData(null));
  }, []);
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
          <ChefHat />
          <b>安心吃好每一餐</b>
        </div>
      </header>
      <section className="quick-plan-grid">
        <button onClick={() => go("健康概览")}>
          <Activity />
          <span><b>查看健康概览</b><small>看今天的安排与真实饮食结构</small></span>
          <ArrowRight />
        </button>
        <button onClick={() => go("单人规划")}>
          <ChefHat />
          <span>
            <b>安排今晚晚餐</b>
            <small>边聊边调整，保留合适的菜</small>
          </span>
          <ArrowRight />
        </button>
        <button onClick={() => go("家庭食材")}>
          <Refrigerator />
          <span>
            <b>看看冰箱能做什么</b>
            <small>
              {data ? `已记录 ${data.fridge_count} 种食材` : "盘点现有食材"}
            </small>
          </span>
          <ArrowRight />
        </button>
        <button onClick={() => go("膳食计划")}>
          <CalendarDays />
          <span>
            <b>规划未来几天</b>
            <small>可切换三日或七日计划</small>
          </span>
          <ArrowRight />
        </button>
        <button onClick={() => go("家庭健康")}>
          <UsersRound />
          <span>
            <b>管理家庭健康与共餐</b>
            <small>协调成员健康差异和整桌搭配</small>
          </span>
          <ArrowRight />
        </button>
        <button onClick={() => go("营养报告")}>
          <FileText />
          <span><b>生成健康营养报告</b><small>个人与团体两条完整流程</small></span>
          <ArrowRight />
        </button>
      </section>
      <div className="home-columns">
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
              <div className="recent-plan" key={plan.id}>
                <CalendarDays />
                <span>
                  <b>{plan.title}</b>
                  <small>
                    {plan.start_date} · {plan.days} 天
                  </small>
                </span>
              </div>
            ))
          ) : (
            <Empty text="还没有保存的膳食方案" />
          )}
        </article>
      </div>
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
    <div className="product-loading">
      <LoaderCircle className="spin" />
      <span>{text}</span>
    </div>
  );
}

export function FridgePage() {
  const [items, setItems] = useState<any[]>([]),
    [loading, setLoading] = useState(true);
  const [name, setName] = useState(""),
    [quantity, setQuantity] = useState(""),
    [unit, setUnit] = useState(""),
    [expire, setExpire] = useState("");
  const [editing, setEditing] = useState("");
  const load = () => {
    setLoading(true);
    api<any[]>("/api/v1/fridge")
      .then(setItems)
      .finally(() => setLoading(false));
  };
  useEffect(() => {
    void load();
  }, []);
  const clearForm = () => {
    setName("");
    setQuantity("");
    setUnit("");
    setExpire("");
    setEditing("");
  };
  const add = async (event: React.FormEvent) => {
    event.preventDefault();
    const body = JSON.stringify({
      ingredient_name: name,
      quantity: quantity ? Number(quantity) : null,
      unit: unit || null,
      expire_date: expire || null,
    });
    await api(editing ? `/api/v1/fridge/${editing}` : "/api/v1/fridge", {
      method: editing ? "PATCH" : "POST",
      body,
    });
    clearForm();
    load();
  };
  const edit = (item: any) => {
    setEditing(item.id);
    setName(item.ingredient_name);
    setQuantity(item.quantity == null ? "" : String(item.quantity));
    setUnit(item.unit || "");
    setExpire(item.expire_date || "");
  };
  const remove = async (id: string) => {
    await api(`/api/v1/fridge/${id}`, { method: "DELETE" });
    load();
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
        <button disabled={!name.trim()}>
          {editing ? <Pencil /> : <Plus />}
          {editing ? "保存修改" : "放入冰箱"}
        </button>
        {editing && (
          <button className="fridge-cancel" type="button" onClick={clearForm}>
            取消
          </button>
        )}
      </form>
      {loading ? (
        <Loading text="正在打开冰箱" />
      ) : items.length ? (
        <div className="fridge-grid">
          {items.map((item) => (
            <article className="fridge-item product-card" key={item.id}>
              <Refrigerator />
              <div>
                <h3>{item.ingredient_name}</h3>
                <p>
                  {item.quantity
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
                  onClick={() => edit(item)}
                  aria-label={`编辑${item.ingredient_name}`}
                >
                  <Pencil />
                </button>
                <button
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
    [conversationId, setConversationId] = useState(createId),
    [conversationMessages, setConversationMessages] = useState<any[]>([]),
    [loading, setLoading] = useState(""),
    [message, setMessage] = useState("");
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

  const loadHousehold = async (id: string) => {
    const value = await api<any>(`/api/v1/households/${id}`);
    setHousehold(value);
    setParticipants(value.members.map((item: any) => item.id));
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
    refresh()
      .catch((reason) => setMessage(familyFeatureError(reason, "家庭健康数据加载失败")))
      .finally(() => setInitializing(false));
  }, []);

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
          display_name: memberName, relationship, age: age ? Number(age) : null,
          member_type: relationship.includes("孩子") || relationship.includes("儿") || relationship.includes("女") ? "CHILD" : "ADULT",
          goals: memberGoals,
          allergies: allergies.split(/[、,，]/).map((x) => x.trim()).filter(Boolean),
          dislikes: dislikes.split(/[、,，]/).map((x) => x.trim()).filter(Boolean),
          diagnosed_conditions: conditions.split(/[、,，]/).map((x) => x.trim()).filter(Boolean),
        }),
      });
      setMemberName(""); setAge(""); setAllergies(""); setDislikes(""); setConditions(""); await loadHousehold(household.id);
      setMessage("家庭成员已加入，后续共餐会使用其已确认的健康信息。 ");
    } catch (reason) { setMessage(reason instanceof Error ? reason.message : "添加失败"); }
    finally { setLoading(""); }
  };
  const openMember = async (id: string) => {
    setSelectedMember(await api(`/api/v1/household-members/${id}`)); setReport(null);
  };
  const uploadReport = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file || !selectedMember || !household) return;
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
    const userMessage = { id: createId(), role: "user", content: mealQuery };
    setConversationMessages((current) => [...current, userMessage]);
    try {
      const value = await api<any>(`/api/v1/household-conversations/${conversationId}/turns`, {
        method: "POST", body: JSON.stringify({
          household_id: household.id, participant_ids: participants, query: mealQuery,
          message: mealQuery, dish_count: 4, client_message_id: userMessage.id,
        }),
      });
      setMeal({ ...value, shared_dishes: value.current_menu || value.menu || [] });
      setConversationMessages((current) => [...current, {
        id: createId(), role: "assistant", content: value.assistant_message || "菜单已根据全家需求更新。",
      }]);
      setMealQuery("");
    } catch (reason) {
      setConversationMessages((current) => current.filter((item) => item.id !== userMessage.id));
      setMessage(reason instanceof Error ? reason.message : "家庭菜单生成失败");
    }
    finally { setLoading(""); }
  };
  const restartMealConversation = () => {
    setConversationId(createId()); setConversationMessages([]); setMeal(null);
    setMealQuery("今晚安排一桌清淡家常饭，兼顾全家健康情况"); setMessage("已开始新的家庭共餐对话。 ");
  };

  if (initializing) return <Loading text="正在读取家庭健康空间" />;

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
        <div className="family-overview"><b>{household?.members?.length || 0}</b><span>位家庭成员</span><small>{household?.attention_count || 0} 项已确认指标需要关注</small></div>
      </header>
      <div className="medical-notice"><ShieldCheck /><span>本系统提供饮食与生活方式辅助信息，不用于疾病诊断或替代医生诊疗。</span></div>
      {message && <p className="inline-feedback">{message}</p>}
      <section className="family-member-grid">
        {(household?.members || []).map((item: any) => (
          <button className={`family-member-card product-card ${selectedMember?.id === item.id ? "active" : ""}`} key={item.id} onClick={() => openMember(item.id)}>
            <span className="member-avatar">{item.display_name.slice(0, 1)}</span>
            <div><b>{item.display_name}</b><small>{item.relationship} {item.age ? `· ${item.age}岁` : ""}</small></div>
            <em>{item.goals.map((code: string) => goalLabel(goals, code)).join("、") || "保持健康"}</em>
          </button>
        ))}
        <form className="add-member-card product-card" onSubmit={addMember}>
          <Plus /><b>添加家庭成员</b>
          <input required value={memberName} onChange={(e) => setMemberName(e.target.value)} placeholder="昵称，如妈妈、宝宝" />
          <div><select value={relationship} onChange={(e) => setRelationship(e.target.value)}>{["本人", "父亲", "母亲", "配偶", "儿子", "女儿", "祖父母", "其他"].map((x) => <option key={x}>{x}</option>)}</select><input type="number" min="0" max="120" value={age} onChange={(e) => setAge(e.target.value)} placeholder="年龄" /></div>
          <select value={memberGoals[0]} onChange={(e) => setMemberGoals([e.target.value])}>{goals.map((goal) => <option value={goal.code} key={goal.code}>{goal.label}</option>)}</select>
          <input value={allergies} onChange={(e) => setAllergies(e.target.value)} placeholder="过敏食材（可选，顿号分隔）" />
          <input value={dislikes} onChange={(e) => setDislikes(e.target.value)} placeholder="明确忌口（可选）" />
          <input value={conditions} onChange={(e) => setConditions(e.target.value)} placeholder="医生明确诊断（可选）" />
          <button disabled={loading === "member"}>加入家庭</button>
        </form>
      </section>
      {selectedMember && <>
        <section className="member-health-detail product-card">
          <div className="card-title"><div><h2>{selectedMember.display_name}的健康档案</h2><p>诊断信息与体检观察指标分开记录</p></div><Target /></div>
          <div className="health-detail-columns">
            <div><h3>当前健康目标</h3><div className="goal-pills">{selectedMember.goals.map((code: string) => <span key={code}>{goalLabel(goals, code)}</span>)}</div></div>
            <div><h3>已确认指标</h3><p>{selectedMember.confirmed_metrics?.length ? `${selectedMember.confirmed_metrics.length} 项结构化记录` : "尚无已确认体检指标"}</p></div>
            <label className="report-upload"><input type="file" accept=".pdf,.jpg,.jpeg,.png,.webp" onChange={uploadReport} disabled={loading === "report"} /><FileText /><span><b>{loading === "report" ? "正在识别" : "上传体检报告"}</b><small>PDF、JPG、PNG、WebP，最大 8MB</small></span></label>
          </div>
          {!!selectedMember.dietary_guidance?.length && <div className="diet-guidance"><h3>饮食关注</h3>{selectedMember.dietary_guidance.map((item: any) => <article key={item.rule_id}><b>{item.title}</b><p>{[...(item.strategy.prefer || []).map((x: string) => `优先：${x}`), ...(item.strategy.reduce || []).map((x: string) => `减少：${x}`)].join("；")}</p><small>来源：{item.evidence.organization} · {item.evidence.document}</small></article>)}</div>}
        </section>
        <MetricTrend metrics={selectedMember.confirmed_metrics || []} />
      </>}
      {report && <section className="report-review product-card">
        <div className="card-title"><div><h2>报告识别结果</h2><p>自动识别不会直接写入档案，请逐项核对</p></div><button className="delete-report-button" type="button" onClick={deleteReport} disabled={loading === "delete-report"}><Trash2 />删除报告</button></div>
        {report.metrics?.length ? <>
          <div className="metric-review-list">{report.metrics.map((item: any, index: number) => <article className={item.decision === "IGNORE" ? "ignored" : ""} key={item.id}><div><b>{item.metric_name}</b><small>原始名称：{item.raw_name}</small></div><label className="metric-value-edit"><input type="number" step="any" value={item.value_numeric ?? ""} disabled={item.decision === "IGNORE"} aria-label={`修改${item.metric_name}数值`} onChange={(event) => setReport((current: any) => ({ ...current, metrics: current.metrics.map((metric: any, metricIndex: number) => metricIndex === index ? { ...metric, value_numeric: event.target.value } : metric) }))} /><span>{item.unit || "未识别单位"}</span></label><span>{item.reference_text ? `报告参考：${item.reference_text}` : "报告未提供参考区间"}</span><div className="metric-review-action"><em className={item.abnormal_flag.toLowerCase()}>{item.abnormal_flag === "HIGH" ? "高于报告范围" : item.abnormal_flag === "LOW" ? "低于报告范围" : item.abnormal_flag === "NORMAL" ? "报告范围内" : "待人工确认"}</em><button type="button" onClick={() => setReport((current: any) => ({ ...current, metrics: current.metrics.map((metric: any, metricIndex: number) => metricIndex === index ? { ...metric, decision: metric.decision === "IGNORE" ? "CONFIRM" : "IGNORE" } : metric) }))}>{item.decision === "IGNORE" ? "恢复" : "忽略"}</button></div></article>)}</div>
          {report.status !== "CONFIRMED" && <button className="primary-wide" onClick={confirmReport} disabled={loading === "confirm"}>{loading === "confirm" ? "正在保存" : "保存确认与修改"}</button>}
        </> : <div className="report-empty"><AlertTriangle /><p>未能可靠识别结构化指标。请上传文字清晰的报告，系统不会猜测缺失数据。</p></div>}
      </section>}
      {!!household?.members?.length && <section className="household-meal-builder product-card">
        <div className="card-title"><div><h2>家庭共餐对话</h2><p>可以继续追加要求、局部替换或否定方案，系统会保留前文约束</p></div><button className="restart-family-chat" type="button" onClick={restartMealConversation}>新对话</button></div>
        <div className="participant-picker">{household.members.map((item: any) => <label key={item.id}><input type="checkbox" checked={participants.includes(item.id)} onChange={(e) => setParticipants((current) => e.target.checked ? [...current, item.id] : current.filter((id) => id !== item.id))} /><span>{item.display_name}</span></label>)}</div>
        {!!conversationMessages.length && <div className="family-chat-history">{conversationMessages.map((item) => <article className={item.role} key={item.id}><b>{item.role === "user" ? "我的要求" : "膳食助手"}</b><p>{item.content}</p></article>)}</div>}
        <form onSubmit={generateMeal}><textarea required value={mealQuery} onChange={(e) => setMealQuery(e.target.value)} placeholder={meal ? "继续说：少放辣、把鱼换掉、回到上一版……" : "描述这一餐的时间、口味和场景"} /><button disabled={loading === "meal" || !participants.length || !mealQuery.trim()}>{loading === "meal" ? "正在协调全家需求" : meal ? "继续调整" : "安排这顿家庭饭"}</button></form>
        {meal && <div className="household-meal-result">
          <h3>全家共享</h3><div className="shared-dish-grid">{(meal.shared_dishes || []).map((dish: any) => <button key={dish.recipe_id} onClick={() => onRecipe(dish.recipe_id)}><b>{dish.name}</b><span>{dish.ingredients?.slice(0, 6).join("、")}</span><small>{dish.ingredient_readiness?.summary || "可查看食材准备情况"}{dish.appliance_suggestions?.[0] ? ` · 适合${dish.appliance_suggestions[0].appliance_name}` : ""}</small></button>)}</div>
          <h3>成员适配</h3><div className="member-adjustments">{(meal.member_adjustments || []).map((item: any) => <article key={item.member_id}><b>{item.display_name}</b><p>{item.focus?.join("、") || "保持食物多样"}</p><small>{item.portion_guidance}</small></article>)}</div>
          {!!meal.conflict_explanations?.length && <div className="conflict-note"><AlertTriangle />{meal.conflict_explanations.map((item: any) => item.resolution).join("；")}</div>}
        </div>}
      </section>}
    </div>
  );
}

export function KitchenPage() {
  const [households, setHouseholds] = useState<any[]>([]),
    [householdId, setHouseholdId] = useState(""),
    [items, setItems] = useState<any[]>([]),
    [category, setCategory] = useState("STEAM_OVEN"),
    [displayName, setDisplayName] = useState("方太蒸烤一体机"),
    [model, setModel] = useState(""),
    [message, setMessage] = useState("");
  const categories: Record<string, string> = { FRIDGE: "冰箱", OVEN: "烤箱", STEAMER: "蒸箱", STEAM_OVEN: "蒸烤一体机", STOVE: "灶具", OTHER: "其他设备" };
  const load = async (id: string) => { setItems(await api(`/api/v1/households/${id}/appliances`)); };
  useEffect(() => { api<any[]>("/api/v1/households").then((value) => { setHouseholds(value); if (value.length) { setHouseholdId(value[0].id); load(value[0].id); } }); }, []);
  const submit = async (event: React.FormEvent) => {
    event.preventDefault(); if (!householdId) return;
    try {
      await api(`/api/v1/households/${householdId}/appliances`, { method: "POST", body: JSON.stringify({ brand: "方太", category, display_name: displayName, model: model || null, capabilities: {}, source: "USER_CONFIRMED" }) });
      setModel(""); setMessage("设备已加入家庭厨房，菜谱详情将展示适配建议。 "); await load(householdId);
    } catch (reason) { setMessage(reason instanceof Error ? reason.message : "添加失败"); }
  };
  return <div className="product-page kitchen-page">
    <header className="product-hero kitchen-hero"><div><p>我的厨房</p><h1>让菜谱适配家里的设备</h1><span>依据真实菜谱烹饪方式提供设备建议，不会伪装远程控制方太厨电。</span></div><div className="home-wellness"><CookingPot /><b>设备适配建议</b></div></header>
    <div className="advice-only"><ShieldCheck /><span>当前为建议模式：系统不会启动设备，也不会在缺少可靠来源时编造温度参数。</span></div>
    {message && <p className="inline-feedback">{message}</p>}
    {!households.length ? <section className="product-card kitchen-empty"><House /><h2>请先创建家庭</h2><p>在“家庭健康”页面创建家庭后即可维护厨房设备。</p></section> : <>
      <form className="appliance-form product-card" onSubmit={submit}>
        <div><CookingPot /><span><b>添加家庭厨电</b><small>型号可选，只记录你确认存在的设备</small></span></div>
        <label><span>设备类型</span><select value={category} onChange={(e) => { setCategory(e.target.value); setDisplayName(`方太${categories[e.target.value]}`); }}>{Object.entries(categories).map(([code, label]) => <option value={code} key={code}>{label}</option>)}</select></label>
        <label><span>显示名称</span><input value={displayName} onChange={(e) => setDisplayName(e.target.value)} /></label>
        <label><span>型号（可选）</span><input value={model} onChange={(e) => setModel(e.target.value)} placeholder="仅填写真实型号" /></label>
        <button>加入我的厨房</button>
      </form>
      <section className="appliance-grid">{items.map((item) => <article className="product-card appliance-card" key={item.id}><span><CookingPot /></span><div><small>{item.brand} · {categories[item.category] || item.category}</small><h2>{item.display_name}</h2><p>{item.model || "未记录具体型号"}</p></div><em>可用</em><footer>仅提供菜谱适配建议</footer></article>)}{!items.length && <div className="product-card kitchen-empty"><CookingPot /><p>还没有记录厨房设备</p></div>}</section>
    </>}
  </div>;
}

export function PlanPage({ onRecipe }: { onRecipe: (id: string) => void }) {
  const [days, setDays] = useState<3 | 7>(3);
  const [query, setQuery] = useState("家常、营养均衡，工作日不要太复杂"),
    [start, setStart] = useState(new Date().toISOString().slice(0, 10));
  const [plans, setPlans] = useState<Record<3 | 7, any>>({ 3: null, 7: null }),
    [loading, setLoading] = useState(false),
    [scenarios, setScenarios] = useState<any[]>([]),
    [scenarioCode, setScenarioCode] = useState(""),
    [message, setMessage] = useState("");
  useEffect(() => {
    api<any>("/api/v1/scenarios")
      .then((value) => setScenarios(value.items || []))
      .catch(() => setScenarios([]));
  }, []);
  const plan = plans[days];
  const scenario = scenarios.find((item) => item.code === scenarioCode);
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
      setPlans((current) => ({ ...current, [selectedDays]: created }));
      const filter = created?.scenario_filter;
      if (filter?.applied) {
        setMessage(
          `已按「${created?.scenario?.name || scenario?.name || "所选场景"}」在三餐候选中排除 ${filter.removed} 道菜谱` +
            `（剩余 ${filter.candidates_after} 道可选）`,
        );
      } else if (filter?.reason) {
        setMessage(filter.reason);
      }
    } catch (reason) {
      setMessage(reason instanceof Error ? reason.message : "生成失败");
    } finally {
      setLoading(false);
    }
  };
  const createShopping = async () => {
    if (!plan) return;
    await api("/api/v1/shopping-list", {
      method: "POST",
      body: JSON.stringify({
        plan_id: plan.id,
        title: `${days}日计划采购清单`,
      }),
    });
    setMessage("购物清单已经生成");
  };
  const replaceMeal = async (meal: any) => {
    if (!plan) return;
    const selectedDays = days;
    setMessage(`正在重新安排${meal.date}的${meal.meal_type}…`);
    try {
      const value = await api(
        `/api/v1/plans/${plan.id}/meals/${meal.id}/replace`,
        {
          method: "POST",
          body: JSON.stringify({
            days: 1,
            start_date: meal.date,
            query: `${query}，请更换这一餐并保持整体计划协调`,
          }),
        },
      );
      setPlans((current) => ({ ...current, [selectedDays]: value }));
      setMessage("只更换了这一餐，其余安排保持不变");
    } catch (reason) {
      setMessage(reason instanceof Error ? reason.message : "更换失败");
    }
  };
  const grouped = useMemo(() => {
    if (!plan) return [];
    const byDate = sortMeals(plan.meals).reduce(
      (all: Record<string, any[]>, meal: any) => {
        (all[meal.date] ||= []).push(meal);
        return all;
      },
      {},
    );
    return Object.entries(byDate).sort(([left], [right]) =>
      left.localeCompare(right),
    );
  }, [plan]);
  return (
    <div className="product-page">
      <PageIntro
        title="膳食计划"
        text="在同一页面切换三日或七日，一次统筹早餐、午餐和晚餐。"
        action={
          <div className="plan-intro-actions">
            <div className="period-switch" role="tablist" aria-label="计划周期">
              {([3, 7] as const).map((value) => (
                <button
                  key={value}
                  type="button"
                  role="tab"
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
            {plan && (
              <button className="outline-action" onClick={createShopping}>
                <ShoppingBasket />
                生成购物清单
              </button>
            )}
          </div>
        }
      />
      <section className="plan-builder product-card">
        <label>
          <span>从哪天开始</span>
          <input
            type="date"
            value={start}
            onChange={(e) => setStart(e.target.value)}
          />
        </label>
        <label className="plan-query">
          <span>这几天怎么吃</span>
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="说说口味、时间和场景"
          />
        </label>
        <label>
          <span>膳食场景</span>
          <select value={scenarioCode} onChange={(e) => setScenarioCode(e.target.value)}>
            <option value="">不指定（按档案）</option>
            {scenarios.map((item) => (
              <option value={item.code} key={item.code}>
                {item.name}
              </option>
            ))}
          </select>
        </label>
        <button onClick={generate} disabled={loading || !query.trim()}>
          {loading ? <LoaderCircle className="spin" /> : <ChefHat />}
          {loading ? "正在统筹" : "生成计划"}
        </button>
      </section>
      {message && (
        <div className="gentle-message" role="status">
          {message}
        </div>
      )}
      {loading ? (
        <Loading text={`正在统筹未来 ${days} 天`} />
      ) : plan ? (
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
                    <button onClick={() => replaceMeal(meal)}>换这一餐</button>
                  </div>
                  <div className="mini-recipe-row">
                    {meal.menu.map((dish: MenuItem) => (
                      <button
                        key={dish.recipe_id}
                        onClick={() => onRecipe(dish.recipe_id)}
                      >
                        <img
                          src={
                            dish.image?.url ||
                            "/assets/images/recipes/recipe-placeholder.svg"
                          }
                          alt=""
                          loading="lazy"
                        />
                        <span>
                          <b>{dish.name}</b>
                          <small>
                            {dish.estimated_minutes} 分钟 ·{" "}
                            {dish.ingredient_readiness?.summary}
                          </small>
                        </span>
                      </button>
                    ))}
                  </div>
                </div>
              ))}
            </section>
          ))}
        </div>
      ) : (
        <Empty text={`输入这几天的需要，生成一份完整的 ${days} 日计划`} />
      )}
    </div>
  );
}

export function ShoppingPage() {
  const [lists, setLists] = useState<any[]>([]),
    [active, setActive] = useState<any>(null),
    [loading, setLoading] = useState(true);
  const [customName, setCustomName] = useState(""),
    [customQuantity, setCustomQuantity] = useState(""),
    [message, setMessage] = useState("");
  const load = (preferredId?: string) =>
    api<any[]>("/api/v1/shopping-list")
      .then(async (values) => {
        setLists(values);
        const next = values.find((item) => item.id === preferredId) || values[0];
        setActive(next ? await api(`/api/v1/shopping-list/${next.id}`) : null);
      })
      .finally(() => setLoading(false));
  useEffect(() => {
    void load();
  }, []);
  const open = async (id: string) =>
    setActive(await api(`/api/v1/shopping-list/${id}`));
  const toggle = async (item: any) =>
    setActive(
      await api(`/api/v1/shopping-list/${active.id}/items/${item.id}`, {
        method: "PATCH",
        body: JSON.stringify({ checked: !item.checked }),
      }),
    );
  const remove = async (item: any) => {
    await api(`/api/v1/shopping-list/${active.id}/items/${item.id}`, {
      method: "DELETE",
    });
    open(active.id);
  };
  const removeList = async (list: any) => {
    if (!window.confirm(`确定删除“${list.title}”吗？清单中的采购项目将一并删除。`)) return;
    setMessage("");
    try {
      await api(`/api/v1/shopping-list/${list.id}`, { method: "DELETE" });
      const preferredId = active?.id === list.id ? undefined : active?.id;
      await load(preferredId);
      setMessage("购物清单已删除");
    } catch (reason) {
      setMessage(reason instanceof Error ? reason.message : "删除失败");
    }
  };
  const addCustom = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!active || !customName.trim()) return;
    setActive(
      await api(`/api/v1/shopping-list/${active.id}/items`, {
        method: "POST",
        body: JSON.stringify({
          ingredient_name: customName,
          quantity_text: customQuantity || null,
        }),
      }),
    );
    setCustomName("");
    setCustomQuantity("");
  };
  const updateQuantity = async (item: any, quantityText: string) =>
    setActive(
      await api(`/api/v1/shopping-list/${active.id}/items/${item.id}`, {
        method: "PATCH",
        body: JSON.stringify({ quantity_text: quantityText }),
      }),
    );
  if (loading) return <Loading text="正在整理购物清单" />;
  return (
    <div className="product-page">
      <PageIntro
        title="购物清单"
        text="从计划中扣除冰箱已有食材，只留下真正需要采购的内容。"
      />
      {message && <div className="gentle-message" role="status">{message}</div>}
      {!lists.length ? (
        <Empty text="还没有购物清单，可以先从膳食计划生成" />
      ) : (
        <div className="shopping-layout">
          <aside className="shopping-index product-card">
            {lists.map((list) => (
              <div
                className={`shopping-index-row ${active?.id === list.id ? "active" : ""}`}
                key={list.id}
              >
                <button className="shopping-index-main" onClick={() => open(list.id)}>
                  <ShoppingBasket />
                  <span>
                    <b>{list.title}</b>
                    <small>{list.created_at.slice(0, 10)}</small>
                  </span>
                </button>
                <button
                  className="shopping-list-delete"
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
            <p>已拥有的食材保留在清单中，方便核对。</p>
            <form className="shopping-add" onSubmit={addCustom}>
              <input
                value={customName}
                onChange={(event) => setCustomName(event.target.value)}
                placeholder="临时添加一种食材"
              />
              <input
                value={customQuantity}
                onChange={(event) => setCustomQuantity(event.target.value)}
                placeholder="数量（可选）"
              />
              <button disabled={!customName.trim()}>
                <Plus />
                添加
              </button>
            </form>
            {active?.items?.map((item: any) => (
              <div
                className={`shopping-item ${item.checked ? "checked" : ""}`}
                key={item.id}
              >
                <button
                  className="check-box"
                  onClick={() => toggle(item)}
                  aria-label={item.checked ? "取消勾选" : "标记已完成"}
                >
                  {item.checked && <Check />}
                </button>
                <span>
                  <b>{item.ingredient_name}</b>
                  <small>{item.already_owned ? "冰箱已有" : "需要采购"}</small>
                </span>
                <input
                  className="shopping-quantity"
                  defaultValue={item.quantity_text || ""}
                  onBlur={(event) => updateQuantity(item, event.target.value)}
                  placeholder="填写数量"
                />
                <button
                  onClick={() => remove(item)}
                  aria-label={`删除${item.ingredient_name}`}
                >
                  <Trash2 />
                </button>
              </div>
            ))}
          </section>
        </div>
      )}
    </div>
  );
}

export function SavedPlansPage() {
  const [plans, setPlans] = useState<any[]>([]),
    [detail, setDetail] = useState<any>(null),
    [conversations, setConversations] = useState<any[]>([]),
    [message, setMessage] = useState("");
  const load = () =>
    Promise.all([
      api<any[]>("/api/v1/plans"),
      api<any[]>("/api/v1/me/conversations"),
    ]).then(([planItems, conversationItems]) => {
      setPlans(planItems);
      setConversations(conversationItems);
    });
  useEffect(() => {
    void load();
  }, []);
  const open = async (id: string) =>
    setDetail(await api(`/api/v1/plans/${id}`));
  const planAction = async (action: "copy" | "regenerate") => {
    if (!detail) return;
    setMessage(action === "copy" ? "正在复制方案…" : "正在重新生成方案…");
    try {
      const created = await api<any>(`/api/v1/plans/${detail.id}/${action}`, { method: "POST" });
      setDetail(created);
      setMessage(action === "copy" ? "方案副本已保存" : "新方案已生成并保存");
      await load();
    } catch (reason) {
      setMessage(reason instanceof Error ? reason.message : "操作失败");
    }
  };
  const removePlan = async (plan: any) => {
    if (!window.confirm(`确定删除“${plan.title}”吗？已生成的购物清单会继续保留。`)) return;
    setMessage("");
    try {
      await api(`/api/v1/plans/${plan.id}`, { method: "DELETE" });
      if (detail?.id === plan.id) setDetail(null);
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
      {plans.length ? (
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
      {detail && (
        <section className="plan-detail product-card">
          <button className="close-inline" onClick={() => setDetail(null)}>
            <X />
          </button>
          <h2>{detail.title}</h2>
          <p>
            {detail.start_date} 开始 · 共 {detail.days} 天
          </p>
          <div className="plan-actions">
            <button onClick={() => planAction("copy")}>复制这份计划</button>
            <button onClick={() => planAction("regenerate")}>重新生成</button>
            <button className="danger-action" onClick={() => removePlan(detail)}>
              删除这份方案
            </button>
          </div>
          <div className="plan-detail-meals">
            {sortMeals(detail.meals).map((meal: any) => (
              <div key={meal.id}>
                <b>
                  {meal.date} · {meal.meal_type}
                </b>
                <span>
                  {meal.menu.map((dish: any) => dish.name).join("、")}
                </span>
              </div>
            ))}
          </div>
        </section>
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
      </section>
    </div>
  );
}

export function FavoritesPage({
  onRecipe,
}: {
  onRecipe: (recipeId: string) => void;
}) {
  const [recipes, setRecipes] = useState<MenuItem[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    api<MenuItem[]>("/api/v1/me/favorites")
      .then(setRecipes)
      .catch((reason) =>
        setError(reason instanceof Error ? reason.message : "收藏加载失败"),
      );
  }, []);
  if (error) return <Empty text={error} />;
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
                  <img src={recipe.image.url} alt="" loading="lazy" />
                ) : (
                  <span className="plate" />
                )}
                <em>
                  {recipe.total_time || recipe.estimated_minutes || 0} 分钟
                </em>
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
                    查看详情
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
  const [profile, setProfile] = useState<Record<string, any> | null>(null);
  const [currentPassword, setCurrentPassword] = useState(""),
    [newPassword, setNewPassword] = useState(""),
    [message, setMessage] = useState("");
  useEffect(() => {
    api("/api/v1/me/profile").then(setProfile);
  }, []);
  if (!profile) return <Loading text="正在读取健康档案" />;
  const fields = [
    ["性别", profile.性别],
    ["年龄", `${profile.年龄} 岁`],
    ["身体质量指数", profile.BMI],
    ["劳动强度", profile.劳动强度 || "未记录"],
    ["健康状态", (profile.特殊人群 || []).join("、") || "普通健康"],
    ["过敏食材", (profile.过敏食材 || []).join("、") || "无"],
    ["健康目标", (profile.健康需求 || []).join("、") || "均衡饮食"],
    ["口味偏好", profile.口味偏好 || "家常"],
  ];
  const changePassword = async (event: React.FormEvent) => {
    event.preventDefault();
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
        <button disabled={!currentPassword || newPassword.length < 10}>
          <Save />
          更新密码
        </button>
        {message && <p role="status">{message}</p>}
      </form>
    </div>
  );
}

function LineTrend({ values }: { values: any[] }) {
  const max = Math.max(1, ...values.map((item) => Number(item.count)));
  const points = values
    .map(
      (item, index) =>
        `${24 + index * (552 / Math.max(1, values.length - 1))},${170 - (Number(item.count) / max) * 126}`,
    )
    .join(" ");
  return (
    <div className="chart-wrap">
      <svg viewBox="0 0 600 200" role="img" aria-label="规划请求趋势折线图">
        <title>规划请求趋势</title>
        <path
          className="chart-grid-line"
          d="M24 170H576M24 107H576M24 44H576"
        />
        <polyline className="trend-line" points={points} />
        {values.map((item, index) => (
          <circle
            key={item.date}
            cx={24 + index * (552 / Math.max(1, values.length - 1))}
            cy={170 - (Number(item.count) / max) * 126}
            r="5"
          >
            <title>
              {item.date}：{item.count} 次
            </title>
          </circle>
        ))}
      </svg>
      <div className="chart-axis">
        <span>{values[0]?.date?.slice(5)}</span>
        <span>{values.at(-1)?.date?.slice(5)}</span>
      </div>
    </div>
  );
}

function Donut({ values }: { values: any[] }) {
  const total = values.reduce((sum, item) => sum + Number(item.value), 0);
  let used = 0;
  const colors = [
    "#0f6b57",
    "#c9823c",
    "#6ca78f",
    "#e0b55d",
    "#7f978e",
    "#b65f4b",
  ];
  const gradient = total
    ? values
        .slice(0, 6)
        .map((item, index) => {
          const start = (used / total) * 360;
          used += Number(item.value);
          return `${colors[index]} ${start}deg ${(used / total) * 360}deg`;
        })
        .join(",")
    : "#e7e2d8 0deg 360deg";
  return (
    <div className="donut-layout">
      <div
        className="donut"
        style={{ background: `conic-gradient(${gradient})` }}
        role="img"
        aria-label="健康需求分布饼图"
      >
        <span>
          <b>{total || "—"}</b>
          <small>档案标签</small>
        </span>
      </div>
      <div className="donut-legend">
        {values.slice(0, 6).map((item, index) => (
          <div key={item.name}>
            <i style={{ background: colors[index] }} />
            <span>{item.name}</span>
            <b>{item.value}</b>
          </div>
        ))}
      </div>
    </div>
  );
}

function Bars({ values }: { values: any[] }) {
  const max = Math.max(1, ...values.map((item) => Number(item.count)));
  return (
    <div className="bar-list" role="img" aria-label="热门菜谱柱状图">
      {values.length ? (
        values.map((item, index) => (
          <div key={item.recipe_id}>
            <span>{index + 1}</span>
            <b>{item.name}</b>
            <i>
              <em style={{ width: `${(Number(item.count) / max) * 100}%` }} />
            </i>
            <strong>{item.count}</strong>
          </div>
        ))
      ) : (
        <Empty text="暂无足够点击与推荐数据" />
      )}
    </div>
  );
}

export function AdminDashboardPage() {
  const [days, setDays] = useState(7),
    [data, setData] = useState<any>(null),
    [healthData, setHealthData] = useState<any>(null);
  useEffect(() => {
    Promise.all([
      api(`/api/v1/admin/dashboard?days=${days}`),
      api("/api/v1/admin/health-dashboard").catch(() => null),
    ]).then(([dashboard, health]) => { setData(dashboard); setHealthData(health); });
  }, [days]);
  if (!data) return <Loading text="正在汇总真实运营数据" />;
  const cards = [
    ["用户总数", data.users_total],
    ["菜谱总数", data.recipes_total],
    ["今日规划", data.planning_today],
    ["今日对话", data.conversations_today],
    ["图谱节点", data.knowledge_graph_nodes ?? "未连接"],
    ["系统状态", data.system_health],
    ["健康报告", healthData?.reports_total ?? 0],
    ["待用户确认", healthData?.reports_pending_confirmation ?? 0],
  ];
  return (
    <div className="product-page admin-page">
      <PageIntro
        title="仪表盘"
        text="只呈现系统真实记录；没有历史数据的指标会明确显示为空。"
        action={
          <div className="period-switch">
            <button
              className={days === 7 ? "active" : ""}
              onClick={() => setDays(7)}
            >
              近 7 天
            </button>
            <button
              className={days === 30 ? "active" : ""}
              onClick={() => setDays(30)}
            >
              近 30 天
            </button>
          </div>
        }
      />
      <div className="admin-stat-grid">
        {cards.map(([label, value]) => (
          <article className="product-card" key={String(label)}>
            <span>{label}</span>
            <strong>{String(value)}</strong>
          </article>
        ))}
      </div>
      <div className="admin-chart-grid">
        <article className="product-card chart-wide">
          <h2>规划请求趋势</h2>
          <p>来自实际推荐日志</p>
          <LineTrend values={data.recommendation_trend} />
        </article>
        <article className="product-card">
          <h2>健康需求分布</h2>
          <p>来自现有健康档案</p>
          <Donut values={data.health_need_distribution} />
        </article>
        <article className="product-card">
          <h2>热门菜谱</h2>
          <p>综合真实推荐与点击</p>
          <Bars values={data.popular_recipes} />
        </article>
      </div>
    </div>
  );
}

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
    <div className="health-rule-list">{items.map((item) => <article className="product-card" key={item.id}>
      <header><div><span>{item.metric_code || item.goal_code || "通用规则"}</span><h2>{item.title}</h2></div><em className={item.active && item.review_status === "APPROVED" ? "enabled" : "disabled"}>{item.active ? "已启用" : "已停用"}</em></header>
      <p>{item.applicable_population || "未填写适用人群"}</p>
      <dl><div><dt>来源机构</dt><dd>{item.source_organization}</dd></div><div><dt>来源文件</dt><dd>{item.source_document}</dd></div><div><dt>版本</dt><dd>{item.source_version || "—"}</dd></div><div><dt>优先级</dt><dd>{item.priority}</dd></div></dl>
      <footer><a href={item.source_url} target="_blank" rel="noreferrer">查看依据</a><select aria-label={`${item.title}审核状态`} value={item.review_status} onChange={(event) => update(item, { review_status: event.target.value })}><option value="PENDING">待审核</option><option value="APPROVED">已审核</option><option value="REJECTED">已驳回</option></select><button onClick={() => update(item, { active: !item.active })}>{item.active ? "停用" : "启用"}</button></footer>
    </article>)}</div>
  </div>;
}

export function AdminUsersPage() {
  const [data, setData] = useState<any>({ items: [] }),
    [query, setQuery] = useState(""),
    [creating, setCreating] = useState(false),
    [resetting, setResetting] = useState<any>(null),
    [message, setMessage] = useState("");
  const [username, setUsername] = useState(""),
    [password, setPassword] = useState(""),
    [role, setRole] = useState("USER"),
    [profileId, setProfileId] = useState("");
  const load = () =>
    api(`/api/v1/admin/users?q=${encodeURIComponent(query)}`).then(setData);
  useEffect(() => {
    void load();
  }, []);
  const toggle = async (item: any) => {
    await api(`/api/v1/admin/users/${item.id}`, {
      method: "PATCH",
      body: JSON.stringify({
        status: item.status === "ACTIVE" ? "DISABLED" : "ACTIVE",
      }),
    });
    load();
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
          profile_id: profileId || null,
        }),
      });
      setUsername("");
      setPassword("");
      setProfileId("");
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
        body: JSON.stringify({ new_password: password }),
      });
      setMessage(`已重置 ${resetting.username} 的密码`);
      setPassword("");
      setResetting(null);
    } catch (reason) {
      setMessage(reason instanceof Error ? reason.message : "重置失败");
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
            onClick={() => setCreating(!creating)}
          >
            <Plus />
            新建账号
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
          <label>
            <span>关联档案编号</span>
            <input
              value={profileId}
              onChange={(event) => setProfileId(event.target.value)}
              placeholder="管理员可留空"
            />
          </label>
          <button disabled={username.length < 3 || password.length < 10}>
            <Plus />
            创建
          </button>
        </form>
      )}
      <div className="admin-toolbar product-card">
        <label>
          <Search />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && load()}
            placeholder="搜索账号"
          />
        </label>
        <button onClick={load}>搜索</button>
      </div>
      <div className="admin-table product-card">
        <div className="admin-table-head">
          <span>账号</span>
          <span>角色</span>
          <span>档案</span>
          <span>状态</span>
          <span>操作</span>
        </div>
        {data.items.map((item: any) => (
          <div className="admin-table-row" key={item.id}>
            <b>{item.username}</b>
            <span>{item.role === "ADMIN" ? "管理员" : "普通用户"}</span>
            <span>{item.profile_id ? `档案 ${item.profile_id}` : "—"}</span>
            <em className={item.status === "ACTIVE" ? "good" : "muted"}>
              {item.status === "ACTIVE" ? "正常" : "已停用"}
            </em>
            <div className="table-actions">
              <button
                onClick={() => {
                  setResetting(item);
                  setPassword("");
                }}
              >
                重置密码
              </button>
              <button onClick={() => toggle(item)}>
                {item.status === "ACTIVE" ? "停用" : "启用"}
              </button>
            </div>
          </div>
        ))}
      </div>
      {resetting && (
        <div
          className="editor-backdrop"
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
              onClick={() => setResetting(null)}
            >
              <X />
            </button>
            <KeyRound />
            <h2>重置 {resetting.username} 的密码</h2>
            <p>保存后该账号的所有现有会话都会失效。</p>
            <input
              autoFocus
              type="password"
              minLength={10}
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              placeholder="输入至少 10 个字符的新密码"
            />
            <button disabled={password.length < 10}>确认重置</button>
          </form>
        </div>
      )}
    </div>
  );
}

export function AdminRecipesPage({
  onRecipe,
}: {
  onRecipe: (id: string) => void;
}) {
  const [data, setData] = useState<any>({ items: [] }),
    [query, setQuery] = useState(""),
    [page, setPage] = useState(0);
  const [editing, setEditing] = useState<any>(null),
    [creating, setCreating] = useState<any>(null),
    [message, setMessage] = useState("");
  const editorRef = useRef<HTMLFormElement>(null);
  useEffect(() => {
    if (!editing && !creating) return;
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    document.body.classList.add("modal-open");
    const frame = requestAnimationFrame(() => editorRef.current?.querySelector<HTMLElement>("textarea, input, button")?.focus());
    return () => {
      cancelAnimationFrame(frame);
      document.body.classList.remove("modal-open");
      previousFocus?.focus();
    };
  }, [editing?.recipe_id, Boolean(creating)]);
  const closeEditor = () => { setEditing(null); setCreating(null); };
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
  const load = () =>
    api(
      `/api/v1/admin/recipes?q=${encodeURIComponent(query)}&offset=${page * 20}&limit=20`,
    ).then(setData);
  useEffect(() => {
    void load();
  }, [page]);
  const toggle = async (item: any) => {
    await api(`/api/v1/admin/recipes/${item.recipe_id}`, {
      method: "PATCH",
      body: JSON.stringify({ active: !item.active }),
    });
    load();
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
    const contentBase64 = await new Promise<string>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result));
      reader.onerror = () => reject(reader.error);
      reader.readAsDataURL(file);
    });
    const value = await api<any>(
      `/api/v1/admin/recipes/${editing.recipe_id}/image`,
      {
        method: "POST",
        body: JSON.stringify({
          content_base64: contentBase64,
          content_type: file.type,
        }),
      },
    );
    setEditing({ ...editing, image: value.image });
    setMessage("图片已保存到项目本地目录");
  };
  const createRecipe = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!creating?.name?.trim() || !creating?.ingredients?.trim()) return;
    try {
      await api("/api/v1/admin/imports", {
        method: "POST",
        body: JSON.stringify({
          filename: `manual-${Date.now()}.json`,
          content: JSON.stringify({
            名称: creating.name.trim(),
            食材清单: creating.ingredients.trim(),
            烹饪步骤: creating.steps?.trim() || "",
            标签: creating.labels?.trim() || "",
          }),
        }),
      });
      setCreating(null);
      setMessage("新菜谱已进入待审核区，审核通过后才会参与推荐");
    } catch (reason) {
      setMessage(reason instanceof Error ? reason.message : "新建菜谱失败");
    }
  };
  return (
    <div className="product-page admin-page">
      <PageIntro
        title="菜谱管理"
        text="原始菜谱保持只读；这里维护扩展字段、审核状态和推荐启停。"
        action={
          <div className="page-actions">
            <button
              className="outline-action"
              onClick={() => setCreating({ name: "", ingredients: "", steps: "", labels: "" })}
            >
              <Plus />新增菜谱
            </button>
            <button className="outline-action" onClick={refreshIndex}>
              <Search />刷新检索索引
            </button>
          </div>
        }
      />
      <div className="admin-toolbar product-card">
        <label>
          <Search />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="搜索菜名、食材或标签"
          />
        </label>
        <button
          onClick={() => {
            setPage(0);
            load();
          }}
        >
          搜索
        </button>
      </div>
      {message && <div className="gentle-message">{message}</div>}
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
              <img src={item.image?.url} alt="" />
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
              <button onClick={() => startEdit(item)}>编辑</button>
              <button onClick={() => toggle(item)}>
                {item.active ? "停用" : "启用"}
              </button>
            </div>
          </div>
        ))}
        <footer className="table-pages">
          <button
            disabled={page === 0}
            onClick={() => setPage((value) => value - 1)}
          >
            上一页
          </button>
          <span>
            第 {page + 1} 页 · 共 {data.total} 道
          </span>
          <button
            disabled={(page + 1) * 20 >= data.total}
            onClick={() => setPage((value) => value + 1)}
          >
            下一页
          </button>
        </footer>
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
      {creating && createPortal(
        <div
          className="editor-backdrop"
          role="dialog"
          aria-modal="true"
          aria-labelledby="recipe-create-title"
          onKeyDown={handleEditorKeyDown}
          onMouseDown={(event) =>
            event.target === event.currentTarget && closeEditor()
          }
        >
          <form ref={editorRef} className="recipe-editor product-card" onSubmit={createRecipe}>
            <button type="button" className="modal-close" onClick={closeEditor} aria-label="关闭新增菜谱">
              <X />
            </button>
            <h2 id="recipe-create-title">新增菜谱</h2>
            <p>提交后先进入审核区，不会直接参与正式推荐。</p>
            <div className="editor-fields">
              <label>
                <span>菜名</span>
                <input
                  required
                  value={creating.name}
                  onChange={(event) =>
                    setCreating({ ...creating, name: event.target.value })
                  }
                />
              </label>
              <label>
                <span>标签</span>
                <input
                  value={creating.labels}
                  onChange={(event) =>
                    setCreating({ ...creating, labels: event.target.value })
                  }
                  placeholder="例如：晚餐、家常、清淡"
                />
              </label>
              <label className="editor-wide">
                <span>食材清单</span>
                <textarea
                  required
                  value={creating.ingredients}
                  onChange={(event) =>
                    setCreating({ ...creating, ingredients: event.target.value })
                  }
                  placeholder="例如：番茄、鸡蛋、葱"
                />
              </label>
              <label className="editor-wide">
                <span>烹饪步骤</span>
                <textarea
                  value={creating.steps}
                  onChange={(event) =>
                    setCreating({ ...creating, steps: event.target.value })
                  }
                />
              </label>
            </div>
            <button className="primary-wide"><Save />提交审核</button>
          </form>
        </div>,
        document.body,
      )}
    </div>
  );
}

export function AdminLogsPage() {
  const [data, setData] = useState<any>(null),
    [page, setPage] = useState(0);
  useEffect(() => {
    api(`/api/v1/admin/logs?offset=${page * 50}&limit=50`).then(setData);
  }, [page]);
  if (!data) return <Loading text="正在读取操作日志" />;
  const actionLabels: Record<string, string> = {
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
            <span>{new Date(item.created_at).toLocaleString("zh-CN")}</span>
            <b>{item.admin_user_id}</b>
            <span>
              <Activity />
              {actionLabels[item.action] || item.action}
            </span>
            <span>{item.target_type}</span>
            <span>{item.target_id || "—"}</span>
          </div>
        ))}
        <footer className="table-pages">
          <button
            disabled={page === 0}
            onClick={() => setPage((value) => value - 1)}
          >
            上一页
          </button>
          <span>
            第 {page + 1} 页 · 共 {data.total} 条
          </span>
          <button
            disabled={(page + 1) * 50 >= data.total}
            onClick={() => setPage((value) => value + 1)}
          >
            下一页
          </button>
        </footer>
      </div>
    </div>
  );
}

export function AdminImportsPage() {
  const [batches, setBatches] = useState<any[]>([]),
    [detail, setDetail] = useState<any>(null),
    [uploading, setUploading] = useState(false),
    [message, setMessage] = useState("");
  const load = () => api<any[]>("/api/v1/admin/imports").then(setBatches);
  useEffect(() => {
    void load();
  }, []);
  const upload = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file) return;
    if (file.size > 2_000_000) {
      setMessage("导入文件不能超过 2MB");
      event.target.value = "";
      return;
    }
    setUploading(true);
    setMessage("");
    try {
      await api("/api/v1/admin/imports", {
        method: "POST",
        body: JSON.stringify({
          filename: file.name,
          content: await file.text(),
        }),
      });
      setMessage("文件已进入待审核区");
      load();
    } catch (reason) {
      setMessage(reason instanceof Error ? reason.message : "导入失败");
    } finally {
      setUploading(false);
      event.target.value = "";
    }
  };
  const open = async (id: string) =>
    setDetail(await api(`/api/v1/admin/imports/${id}`));
  const review = async (id: string, status: "APPROVED" | "REJECTED") => {
    await api(`/api/v1/admin/import-items/${id}/review`, {
      method: "POST",
      body: JSON.stringify({ status }),
    });
    if (detail) open(detail.id);
    load();
  };
  return (
    <div className="product-page admin-page">
      <PageIntro
        title="外部数据导入"
        text="CSV 和 JSON 会依次经过清洗、查重与人工审核，审核前不会进入正式推荐。"
        action={
          <label className="upload-button">
            <Upload />
            {uploading ? "正在校验" : "选择文件"}
            <input type="file" accept=".csv,.json" onChange={upload} />
          </label>
        }
      />
      {message && <div className="gentle-message">{message}</div>}
      <div className="import-grid">
        {batches.map((batch) => (
          <button
            className="import-batch product-card"
            onClick={() => open(batch.id)}
            key={batch.id}
          >
            <PackageCheck />
            <span>
              <b>{batch.filename}</b>
              <small>
                {batch.total_records} 条 ·{" "}
                {batch.status === "PENDING" ? "待审核" : "已完成"}
              </small>
            </span>
            <ArrowRight />
          </button>
        ))}
      </div>
      {!batches.length && <Empty text="还没有外部导入批次" />}
      {detail && (
        <section className="import-detail product-card">
          <button className="close-inline" onClick={() => setDetail(null)}>
            <X />
          </button>
          <h2>{detail.filename}</h2>
          {detail.items.map((item: any) => (
            <div className="import-record" key={item.id}>
              <span>
                <b>{item.normalized_data.名称}</b>
                <small>
                  {item.duplicate_recipe_id ? "发现同名菜谱" : "未发现同名菜谱"}
                </small>
              </span>
              <em>
                {item.review_status === "PENDING"
                  ? "待审核"
                  : item.review_status === "APPROVED"
                    ? "已通过"
                    : "已拒绝"}
              </em>
              {item.review_status === "PENDING" && (
                <div>
                  <button onClick={() => review(item.id, "APPROVED")}>
                    <Check />
                    通过
                  </button>
                  <button onClick={() => review(item.id, "REJECTED")}>
                    <X />
                    拒绝
                  </button>
                </div>
              )}
            </div>
          ))}
        </section>
      )}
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
              <a href={item.source_url || "#"} target="_blank" rel="noreferrer">
                {item.source_document || "查看依据"}
              </a>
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

export function AdminGraphPage() {
  const [status, setStatus] = useState<any>(null),
    [graph, setGraph] = useState<any>(null),
    [query, setQuery] = useState(""),
    [busy, setBusy] = useState(false),
    [message, setMessage] = useState("");
  const loadStatus = () =>
    api<any>("/api/v1/knowledge-graph/status")
      .then(setStatus)
      .catch((reason) => setMessage(reason instanceof Error ? reason.message : "图谱状态读取失败"));
  const explore = async () => {
    setBusy(true);
    setMessage("");
    try {
      setGraph(await api<any>(`/api/v1/knowledge-graph?query=${encodeURIComponent(query)}&recipe_limit=8&edge_limit=40`));
    } catch (reason) {
      setMessage(reason instanceof Error ? reason.message : "图谱查询失败");
    } finally {
      setBusy(false);
    }
  };
  const sync = async () => {
    setBusy(true);
    setMessage("正在从菜谱库增量同步图谱…");
    try {
      const value = await api<any>("/api/v1/knowledge-graph/sync", { method: "POST" });
      setMessage(`同步完成：${value.recipes ?? "—"} 道菜谱，${value.nodes ?? "—"} 个节点。`);
      await loadStatus();
    } catch (reason) {
      setMessage(reason instanceof Error ? reason.message : "同步失败");
    } finally {
      setBusy(false);
    }
  };
  useEffect(() => {
    void loadStatus();
  }, []);
  return (
    <div className="product-page admin-page">
      <PageIntro
        title="知识图谱管理"
        text="查看图数据库连接与规模、按菜谱探索局部关系网络、从菜谱库增量同步；图谱数据由结构化字段生成，可反查。"
      />
      {message && <p className="inline-feedback">{message}</p>}
      <section className="product-card">
        <header>
          <div>
            <span>Neo4j</span>
            <h2>{status?.connected ? "已连接" : status?.fallback ? "未连接（本地降级）" : status ? "未连接" : "读取中"}</h2>
          </div>
          <button onClick={sync} disabled={busy}>
            {busy ? "处理中" : "增量同步"}
          </button>
        </header>
        <dl>
          <div><dt>{status?.fallback ? "菜谱库（本地）" : "菜谱节点"}</dt><dd>{status?.recipes ?? "—"}</dd></div>
          <div><dt>{status?.fallback ? "用户档案（本地）" : "用户档案"}</dt><dd>{status?.users ?? "—"}</dd></div>
          <div><dt>节点总数</dt><dd>{status?.fallback ? "—" : status?.nodes ?? "—"}</dd></div>
          <div><dt>关系总数</dt><dd>{status?.fallback ? "—" : status?.relationships ?? "—"}</dd></div>
        </dl>
        <p>{status?.message || "正在获取图数据库状态"}</p>
      </section>
      <section className="product-card">
        <header>
          <div>
            <span>局部关系网络</span>
            <h2>按菜谱或食材探索</h2>
          </div>
        </header>
        <div className="plan-builder">
          <label className="plan-query">
            <span>关键词</span>
            <input
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="如 三文鱼、西兰花、清蒸"
            />
          </label>
          <button onClick={explore} disabled={busy}>
            探索图谱
          </button>
        </div>
        {graph && (
          <p>
            命中 {graph.nodes?.length || 0} 个节点、{graph.edges?.length || 0} 条关系：
            {(graph.nodes || []).slice(0, 12).map((node: any) => node.label || node.name).filter(Boolean).join("、")}
          </p>
        )}
      </section>
    </div>
  );
}

export function AdminAppliancesPage() {
  const [items, setItems] = useState<any[]>([]),
    [loading, setLoading] = useState(true),
    [message, setMessage] = useState("");
  const load = () => {
    setLoading(true);
    api<any>("/api/v1/admin/appliances")
      .then((value) => setItems(value.items || []))
      .catch((reason) => setMessage(reason instanceof Error ? reason.message : "厨电读取失败"))
      .finally(() => setLoading(false));
  };
  useEffect(load, []);
  const toggle = async (item: any) => {
    setMessage("");
    try {
      const updated = await api<any>(`/api/v1/admin/appliances/${item.id}`, {
        method: "PATCH",
        body: JSON.stringify({ status: item.status === "AVAILABLE" ? "INACTIVE" : "AVAILABLE" }),
      });
      setItems((current) => current.map((row) => (row.id === item.id ? { ...row, ...updated } : row)));
      setMessage(`${updated.display_name || updated.category} 状态已更新。`);
    } catch (reason) {
      setMessage(reason instanceof Error ? reason.message : "更新失败");
    }
  };
  if (loading) return <Loading text="正在读取厨电设备" />;
  return (
    <div className="product-page admin-page">
      <PageIntro
        title="厨电设备"
        text="按家庭汇总已登记厨电，维护登记与启停状态；本系统仅给出设备与火候适配建议，不会远程控制厨电。"
      />
      {message && <p className="inline-feedback">{message}</p>}
      <div className="health-rule-list">
        {items.map((item) => (
          <article className="product-card" key={item.id}>
            <header>
              <div>
                <span>{item.household_name || "未关联家庭"}</span>
                <h2>{item.display_name || item.category}</h2>
              </div>
              <em className={item.status === "AVAILABLE" ? "enabled" : "disabled"}>
                {item.status === "AVAILABLE" ? "可用" : "已停用"}
              </em>
            </header>
            <dl>
              <div><dt>品牌</dt><dd>{item.brand || "—"}</dd></div>
              <div><dt>类别</dt><dd>{item.category || "—"}</dd></div>
              <div><dt>型号</dt><dd>{item.model || "—"}</dd></div>
              <div><dt>来源</dt><dd>{item.source || "—"}</dd></div>
            </dl>
            <footer>
              <button onClick={() => toggle(item)}>
                {item.status === "ACTIVE" ? "停用" : "启用"}
              </button>
            </footer>
          </article>
        ))}
        {!items.length && <p className="inline-feedback">暂无已登记的厨电设备。</p>}
      </div>
    </div>
  );
}

export function RecipeDetailModal({
  recipeId,
  close,
  openGraph,
}: {
  recipeId: string;
  close: () => void;
  openGraph?: (name: string) => void;
}) {
  const [recipe, setRecipe] = useState<any>(null),
    [favorite, setFavorite] = useState(false),
    [actionMessage, setActionMessage] = useState(""),
    [applianceSuggestions, setApplianceSuggestions] = useState<any[]>([]);
  useEffect(() => {
    api<any>(`/api/v1/recipes/${recipeId}/detail`).then((value) => { setRecipe(value); setFavorite(Boolean(value.favorite)); });
    api<any[]>("/api/v1/households").then((items) => {
      if (!items.length) return;
      api<any>(`/api/v1/households/${items[0].id}/recipes/${recipeId}/appliance-suggestions`)
        .then((value) => setApplianceSuggestions(value.suggestions || []))
        .catch(() => setApplianceSuggestions([]));
    }).catch(() => setApplianceSuggestions([]));
  }, [recipeId]);
  const toggleFavorite = async () => {
    const result = await api<any>(`/api/v1/recipes/${recipeId}/favorite`, {
      method: "POST",
    });
    setFavorite(result.favorite);
  };
  const addToShopping = async () => {
    try {
      await api("/api/v1/shopping-list", {
        method: "POST",
        body: JSON.stringify({
          recipe_ids: [recipeId],
          title: `${recipe.name}采购清单`,
        }),
      });
      setActionMessage("缺少的食材已加入购物清单");
    } catch (reason) {
      setActionMessage(reason instanceof Error ? reason.message : "加入购物清单失败");
    }
  };
  return (
    <div
      className="recipe-modal-backdrop"
      onMouseDown={(event) => event.target === event.currentTarget && close()}
      role="presentation"
    >
      <article
        className="recipe-modal"
        role="dialog"
        aria-modal="true"
        aria-label="菜谱详情"
      >
        <button
          className="modal-close"
          onClick={close}
          aria-label="关闭菜谱详情"
        >
          <X />
        </button>
        {!recipe ? (
          <Loading text="正在打开菜谱" />
        ) : (
          <>
            <div className="recipe-detail-cover">
              <img src={recipe.image?.url} alt={`${recipe.name}成品图`} />
              <div>
                <span>{recipe.difficulty}</span>
                <h1>{recipe.name}</h1>
                <p>{recipe.description}</p>
                <div>
                  <b>
                    <Clock3 />
                    {recipe.estimated_minutes} 分钟
                  </b>
                  <b>
                    <ChefHat />
                    {(recipe.cooking_methods || []).join("、") || "家常做法"}
                  </b>
                </div>
              </div>
            </div>
            <div className="recipe-detail-actions">
              <div>
                <button onClick={toggleFavorite}>
                  <Heart className={favorite ? "filled" : ""} />
                  {favorite ? "已收藏" : "收藏菜谱"}
                </button>
                <button onClick={addToShopping}>
                  <ShoppingBasket />加入购物清单
                </button>
                {openGraph && <button onClick={() => openGraph(recipe.name)}><Network />查看关联图谱</button>}
              </div>
              <span>{actionMessage || recipe.ingredient_readiness?.summary}</span>
            </div>
            <section>
              <h2>为什么适合我</h2>
              <p>{recipe.recommendation_reason}</p>
            </section>
            <section className="recipe-appliance-fit">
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
            </section>
            <section>
              <h2>所需食材</h2>
              <div className="ingredient-checks">
                {recipe.ingredient_readiness.required_ingredients.map(
                  (name: string) => (
                    <span
                      className={
                        recipe.ingredient_readiness.available_ingredients.includes(
                          name,
                        )
                          ? "available"
                          : "missing"
                      }
                      key={name}
                    >
                      {recipe.ingredient_readiness.available_ingredients.includes(
                        name,
                      ) ? (
                        <Check />
                      ) : (
                        <ShoppingBasket />
                      )}
                      {name}
                    </span>
                  ),
                )}
              </div>
            </section>
            <section>
              <h2>烹饪步骤</h2>
              <ol className="recipe-steps">
                {recipe.steps?.map((step: any, index: number) => (
                  <li key={step.number || index}>
                    <b>{index + 1}</b>
                    <span>{step.text}</span>
                  </li>
                )) || (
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
              </span>
            </footer>
          </>
        )}
      </article>
    </div>
  );
}
