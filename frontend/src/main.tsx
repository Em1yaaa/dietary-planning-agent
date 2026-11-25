import React, { Suspense, lazy, useEffect, useRef, useState } from "react";
import {
  BarChart3,
  Bell,
  BookOpen,
  Check,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  CalendarDays,
  Clock3,
  Database,
  FileText,
  FlaskConical,
  HeartPulse,
  Home,
  LayoutDashboard,
  List,
  LogOut,
  MessageSquare,
  Network,
  Refrigerator,
  SearchCheck,
  Shield,
  ShoppingBasket,
  RefreshCw,
  RotateCcw,
  Search,
  Send,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  UserRound,
  Users,
  Utensils,
  X,
  Zap,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { createRoot } from "react-dom/client";
import { createPortal } from "react-dom";
import {
  AdminAppliancesPage,
  AdminDashboardPage,
  AdminGraphPage,
  AdminHealthRulesPage,
  AdminLogsPage,
  AdminRecipesPage,
  AdminScenariosPage,
  AdminUsersPage,
  FavoritesPage,
  FamilyHealthPage,
  FridgePage,
  KitchenPage,
  LoginScreen,
  MyProfilePage,
  PlanPage,
  RecipeDetailModal,
  SavedPlansPage,
  ShoppingPage,
  UserHome,
} from "./components/ProductPages";
import {
  Account,
  api,
  clearSession,
  getSession,
  logout,
  Session,
} from "./services/api";
import "./style.css";
import "./reporting.css";
import { createId } from "./utils/id";

const HealthOverviewPage = lazy(() => import("./reporting/HealthOverviewPage").then((module) => ({ default: module.HealthOverviewPage })));
const NutritionReportPage = lazy(() => import("./reporting/ReportWorkspace").then((module) => ({ default: module.NutritionReportPage })));

const PAGE_SIZE = 12;
type Tab =
  | "首页"
  | "登录"
  | "我的首页"
  | "健康概览"
  | "智能总览"
  | "单人规划"
  | "多人宴请"
  | "家庭健康"
  | "家庭食材"
  | "我的厨房"
  | "膳食计划"
  | "购物清单"
  | "我的方案"
  | "我的收藏"
  | "个人档案"
  | "营养报告"
  | "菜谱库"
  | "仪表盘"
  | "健康规则"
  | "用户管理"
  | "用户档案"
  | "菜谱管理"
  | "系统日志"
  | "场景设置"
  | "图谱管理"
  | "厨电设备"
  | "评测中心";
type User = {
  id: number;
  性别: string;
  年龄: number;
  BMI: number;
  特殊人群: string[];
  过敏食材: string[];
  口味偏好: string;
  健康需求: string[];
  劳动强度?: string;
  孕周期?: string | null;
  身高_cm?: number;
  体重_kg?: number;
  体检指标?: Record<string, string | number>;
};
type Message = { role: "user" | "assistant"; text: string };
type GraphNodeType =
  | "recipe"
  | "ingredient"
  | "tag"
  | "method"
  | "source"
  | "profile"
  | "health_status"
  | "allergen"
  | "health_goal"
  | "taste"
  | "metric"
  | "profile_attribute"
  | "meal_type"
  | "population"
  | "nutrition_role"
  | "entity";
type GraphNode = {
  id: string;
  label: string;
  type: GraphNodeType;
  properties: Record<string, any>;
};
type GraphEdge = {
  id: string;
  source: string;
  target: string;
  type: string;
  label: string;
};
type GraphPayload = {
  nodes: GraphNode[];
  edges: GraphEdge[];
  summary: Record<string, any>;
  query: string;
};
type GraphPoint = { x: number; y: number };

const asList = (value: any): any[] => (Array.isArray(value) ? value : []);
const asText = (value: any, fallback = "") =>
  typeof value === "string" || typeof value === "number"
    ? String(value)
    : fallback;
const joinText = (value: any) =>
  Array.isArray(value)
    ? value
        .map((x) => asText(x))
        .filter(Boolean)
        .join("、")
    : asText(value);
const toPercent = (value: any): number | null =>
  value === null ||
  value === undefined ||
  value === "" ||
  !Number.isFinite(Number(value))
    ? null
    : Math.max(0, Math.min(100, Number(value) * 100));
const dataCompleteness = (data: any): number | null => {
  const total = Number(data?.data_quality?.total_recipes);
  if (!total) return null;
  const missing =
    Number(data.data_quality?.missing_ingredients || 0) +
    Number(data.data_quality?.missing_steps || 0) +
    Number(data.data_quality?.missing_label || 0);
  return Math.max(0, Math.min(100, (1 - missing / (total * 3)) * 100));
};
const observedScore = (data: any): number | null => {
  if (!data) return null;
  const values = [
    toPercent(data.safety?.hard_constraint_satisfaction_rate),
    toPercent(data.recipe_authenticity_rate),
    toPercent(data.competition?.official_dialog_pass_rate),
    toPercent(data.competition?.extended_dialog_pass_rate),
    toPercent(data.multi_user?.user_coverage),
    toPercent(data.multi_user?.taste_diversity),
    toPercent(data.conversation?.constraint_retention_rate),
    toPercent(data.conversation?.minimal_change_score),
    toPercent(data.conversation?.conflict_detection_rate),
    toPercent(data.nutrition?.average_structure_score),
    toPercent(
      data.performance_ms?.radar_score ??
        data.performance_ms?.application_score,
    ),
    dataCompleteness(data),
  ].filter((x): x is number => x !== null);
  return values.length
    ? Math.round(values.reduce((sum, value) => sum + value, 0) / values.length)
    : null;
};

class PageErrorBoundary extends React.Component<
  { children: React.ReactNode },
  { message: string }
> {
  state = { message: "" };
  static getDerivedStateFromError(error: Error) {
    return { message: error.message || "页面数据暂时无法显示" };
  }
  componentDidCatch(error: Error) {
    console.error("Page render failed", error);
  }
  render() {
    return this.state.message ? (
      <div className="page-error">
        <ShieldCheck />
        <h2>这个页面刚刚遇到一个显示问题</h2>
        <p>{this.state.message}</p>
        <button onClick={() => location.reload()}>重新加载页面</button>
      </div>
    ) : (
      this.props.children
    );
  }
}

function Logo({ compact = false }: { compact?: boolean }) {
  return (
    <span className={`brand ${compact ? "compact" : ""}`}>
      <svg className="brand-mark" viewBox="0 0 64 64" aria-hidden="true">
        <defs>
          <linearGradient id="logoGold" x1="0" y1="0" x2="1" y2="1">
            <stop stopColor="#d7a85d" />
            <stop offset="1" stopColor="#87501f" />
          </linearGradient>
        </defs>
        <path
          d="M12 11h34a6 6 0 0 1 0 12H25v9h13a6 6 0 0 1 0 12H25v8H12z"
          fill="url(#logoGold)"
        />
        <path
          d="M47 20v32M38 29h20"
          fill="none"
          stroke="#69b69e"
          strokeWidth="7"
          strokeLinecap="round"
        />
        <path d="M20 48c7-9 14-10 22-9-3 9-9 14-20 13" fill="#69b69e" />
      </svg>
      {!compact && (
        <span>
          <b>方太膳食智研</b>
          <small>个性化膳食智能系统</small>
        </span>
      )}
    </span>
  );
}

function Ambient() {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const canvas = ref.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    let frame = 0,
      dots: { x: number; y: number; r: number; s: number }[] = [];
    const size = () => {
      const d = Math.min(devicePixelRatio, 2);
      canvas.width = innerWidth * d;
      canvas.height = innerHeight * d;
      ctx.setTransform(d, 0, 0, d, 0, 0);
      dots = Array.from(
        { length: Math.min(44, Math.floor(innerWidth / 30)) },
        () => ({
          x: Math.random() * innerWidth,
          y: Math.random() * innerHeight,
          r: Math.random() * 1.2 + 0.3,
          s: Math.random() * 0.12 + 0.025,
        }),
      );
    };
    const draw = () => {
      ctx.clearRect(0, 0, innerWidth, innerHeight);
      ctx.fillStyle = "rgba(173,106,44,.23)";
      dots.forEach((p) => {
        p.y -= p.s;
        if (p.y < 0) p.y = innerHeight;
        ctx.beginPath();
        ctx.arc(p.x, p.y, p.r, 0, 7);
        ctx.fill();
      });
      frame = requestAnimationFrame(draw);
    };
    size();
    draw();
    addEventListener("resize", size, { passive: true });
    return () => {
      cancelAnimationFrame(frame);
      removeEventListener("resize", size);
    };
  }, []);
  return <canvas ref={ref} id="ambient" aria-hidden="true" />;
}

function App() {
  const [tab, setTab] = useState<Tab>("首页"),
    [users, setUsers] = useState<User[]>([]),
    [stats, setStats] = useState<any>({});
  const [session, setSession] = useState<Session | null>(getSession),
    account: Account | null = session?.user ?? null;
  const [singleOut, setSingleOut] = useState<any>(),
    [groupOut, setGroupOut] = useState<any>();
  const [singleQuery, setSingleQuery] = useState("今晚想吃清淡一点的家常饭"),
    [groupQuery, setGroupQuery] = useState(
      "六人家常宴请，45分钟内，一个人不吃辣，主菜想吃鱼，食材尽量共用",
    );
  const [singleSelected, setSingleSelected] = useState<string[]>(["1"]),
    [participantCount, setParticipantCount] = useState(6);
  const [loading, setLoading] = useState(""),
    [error, setError] = useState(""),
    [toast, setToast] = useState("");
  const [recipes, setRecipes] = useState<any[]>([]),
    [recipeTotal, setRecipeTotal] = useState(0),
    [recipeQuery, setRecipeQuery] = useState(""),
    [recipePage, setRecipePage] = useState(1);
  const [evaluation, setEvaluation] = useState<any>(),
    [singleConversationId, setSingleConversationId] = useState(createId),
    [groupConversationId, setGroupConversationId] = useState(createId);
  const [singleMessages, setSingleMessages] = useState<Message[]>([]),
    [groupMessages, setGroupMessages] = useState<Message[]>([]);
  const [detailRecipeId, setDetailRecipeId] = useState("");
  const inFlightRef = useRef(new Set<string>());

  useEffect(() => {
    api("/health")
      .then(setStats)
      .catch((e) => setError(e.message));
  }, []);
  useEffect(() => {
    if (!account) {
      setUsers([]);
      return;
    }
    const path =
      account.role === "ADMIN"
        ? "/api/v1/admin/profiles"
        : "/api/v1/me/profile";
    api(path)
      .then((data) => {
        const list = Array.isArray(data) ? data : [data];
        setUsers(list);
        if (list.length) setSingleSelected([String(list[0].id)]);
      })
      .catch((e) => {
        setError(e.message);
        if (e.message.includes("登录")) {
          clearSession();
          setSession(null);
          setTab("登录");
        }
      });
    if (account.role === "ADMIN")
      api("/api/v1/evaluation/latest")
        .then(setEvaluation)
        .catch(() => undefined);
  }, [account?.id, account?.role]);
  useEffect(() => {
    if (tab === "菜谱库") loadRecipes(recipePage);
    if (tab === "评测中心")
      api("/api/v1/evaluation/latest")
        .then(setEvaluation)
        .catch((e) => setError(e.message));
  }, [tab, recipePage]);
  useEffect(() => {
    if (!toast) return;
    const id = setTimeout(() => setToast(""), 2600);
    return () => clearTimeout(id);
  }, [toast]);
  useEffect(() => {
    const move = (e: PointerEvent) => {
      document.documentElement.style.setProperty("--mx", e.clientX + "px");
      document.documentElement.style.setProperty("--my", e.clientY + "px");
    };
    addEventListener("pointermove", move, { passive: true });
    return () => removeEventListener("pointermove", move);
  }, []);

  async function loadRecipes(page = 1) {
    setLoading("recipes");
    setError("");
    try {
      const offset = (page - 1) * PAGE_SIZE;
      const data = await api(
        `/api/v1/recipes?q=${encodeURIComponent(recipeQuery)}&offset=${offset}&limit=${PAGE_SIZE}`,
      );
      setRecipes(data.items);
      setRecipeTotal(data.total);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setLoading("");
    }
  }
  async function runSingle(override?: string, removeConstraintId?: string) {
    const sent = (typeof override === "string" ? override : singleQuery).trim();
    if (!sent || !singleSelected[0] || inFlightRef.current.has("single")) return;
    inFlightRef.current.add("single");
    const clientMessageId = createId();
    setSingleMessages((old) => [...old, { role: "user", text: sent }]);
    setSingleQuery("");
    setLoading("single");
    setError("");
    try {
      const result = await api(
        `/v1/conversations/${singleConversationId}/turns`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            user_id: singleSelected[0],
            query: sent,
            dish_count: 4,
            client_message_id: clientMessageId,
            remove_constraint_id: removeConstraintId,
          }),
        },
      );
      setSingleOut(result);
      setSingleMessages((old) => [
        ...old,
        {
          role: "assistant",
          text: asText(result.assistant_message, "菜单已更新。"),
        },
      ]);
      setToast("单人需求已应用到当前菜单");
    } catch (e: any) {
      setError(e.message);
      setSingleMessages((old) => [
        ...old,
        { role: "assistant", text: `本轮未修改菜单：${e.message}` },
      ]);
    } finally {
      inFlightRef.current.delete("single");
      setLoading("");
    }
  }
  async function runGroup(override?: string, removeConstraintId?: string) {
    const sent = (typeof override === "string" ? override : groupQuery).trim();
    if (!sent || inFlightRef.current.has("group")) return;
    inFlightRef.current.add("group");
    const clientMessageId = createId();
    setGroupMessages((old) => [...old, { role: "user", text: sent }]);
    setGroupQuery("");
    setLoading("group");
    setError("");
    try {
      const dishCount = Math.min(
        12,
        Math.max(4, Math.ceil(participantCount * 1.1)),
      );
      const result = await api(
        `/v1/group-conversations/${groupConversationId}/turns`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            participant_count: participantCount,
            query: sent,
            dish_count: dishCount,
            client_message_id: clientMessageId,
            remove_constraint_id: removeConstraintId,
          }),
        },
      );
      setGroupOut(result);
      if (Number(result.participant_count))
        setParticipantCount(Number(result.participant_count));
      setGroupMessages((old) => [
        ...old,
        {
          role: "assistant",
          text: asText(result.assistant_message, "宴请菜单已更新。"),
        },
      ]);
      setToast(
        `${Number(result.participant_count) || participantCount} 人宴请需求已应用`,
      );
    } catch (e: any) {
      setError(e.message);
      setGroupMessages((old) => [
        ...old,
        { role: "assistant", text: `本轮未修改菜单：${e.message}` },
      ]);
    } finally {
      inFlightRef.current.delete("group");
      setLoading("");
    }
  }
  const changeSingleUser = (value: string[]) => {
    setSingleSelected(value);
    setSingleConversationId(createId());
    setSingleMessages([]);
    setSingleOut(undefined);
    setSingleQuery("");
  };
  const changeParticipantCount = (value: number) => {
    setParticipantCount(value);
    setGroupConversationId(createId());
    setGroupMessages([]);
    setGroupOut(undefined);
    setGroupQuery("");
  };
  const go = (next: Tab) => {
    setTab(next);
    setError("");
    window.scrollTo({ top: 0, behavior: "smooth" });
  };
  const enter = () =>
    account
      ? go(account.role === "ADMIN" ? "仪表盘" : "我的首页")
      : go("登录");
  const signedIn = (value: Session) => {
    setSession(value);
    go(value.user.role === "ADMIN" ? "仪表盘" : "我的首页");
  };
  const signOut = async () => {
    await logout();
    setSession(null);
    setUsers([]);
    go("首页");
  };
  const userNav = [
    { name: "我的首页" as Tab, icon: Home },
    { name: "健康概览" as Tab, icon: BarChart3 },
    { name: "单人规划" as Tab, icon: UserRound },
    { name: "多人宴请" as Tab, icon: Users },
    { name: "家庭健康" as Tab, icon: HeartPulse },
    { name: "家庭食材" as Tab, icon: Refrigerator },
    { name: "我的厨房" as Tab, icon: Utensils },
    { name: "膳食计划" as Tab, icon: CalendarDays },
    { name: "购物清单" as Tab, icon: ShoppingBasket },
    { name: "菜谱库" as Tab, icon: BookOpen },
    { name: "我的方案" as Tab, icon: SearchCheck },
    { name: "我的收藏" as Tab, icon: HeartPulse },
    { name: "个人档案" as Tab, icon: HeartPulse },
    { name: "营养报告" as Tab, icon: FileText },
  ];
  const adminNav = [
    { name: "仪表盘" as Tab, icon: LayoutDashboard },
    { name: "健康规则" as Tab, icon: ShieldCheck },
    { name: "场景设置" as Tab, icon: SlidersHorizontal },
    { name: "用户管理" as Tab, icon: Users },
    { name: "用户档案" as Tab, icon: HeartPulse },
    { name: "菜谱管理" as Tab, icon: BookOpen },
    { name: "菜谱库" as Tab, icon: Database },
    { name: "图谱管理" as Tab, icon: Network },
    { name: "厨电设备" as Tab, icon: Refrigerator },
    { name: "系统日志" as Tab, icon: List },
    { name: "评测中心" as Tab, icon: BarChart3 },
  ];
  const nav = account?.role === "ADMIN" ? adminNav : userNav;
  if (tab === "首页") return <Landing enter={enter} />;
  if (tab === "登录" || !account)
    return <LoginScreen onLogin={signedIn} onBack={() => go("首页")} />;
  return (
    <div className="app">
      <a className="skip" href="#content">
        跳到主要内容
      </a>
      <Ambient />
      <div className="pointer-glow" aria-hidden="true" />
      <div className="grain" aria-hidden="true" />
      <aside className="sidebar">
        <button
          className="brand-button"
          onClick={() => go("首页")}
          aria-label="返回首页"
        >
          <Logo />
        </button>
        <div className="side-label">
          {account.role === "ADMIN" ? "管理后台" : "我的膳食空间"}
        </div>
        <nav className="nav-list" aria-label="主导航">
          {nav.map(({ name, icon: Icon }) => (
            <button
              key={name}
              className={`nav-item ${tab === name ? "active" : ""}`}
              onClick={() => go(name)}
              aria-current={tab === name ? "page" : undefined}
            >
              <Icon aria-hidden="true" />
              <span>{name === "菜谱库" ? "菜谱知识库" : name}</span>
            </button>
          ))}
        </nav>
        <div className="side-foot account-foot">
          <div>
            <span className="account-dot">
              {account.username.slice(0, 1).toUpperCase()}
            </span>
            <b>{account.username}</b>
          </div>
          <p>{account.role === "ADMIN" ? "管理员账号" : "普通用户账号"}</p>
          <button onClick={signOut}>
            <LogOut />
            退出登录
          </button>
        </div>
      </aside>
      <div className="shell">
        <header className="topbar">
          <div className="breadcrumb">
            <span>方太膳食智研</span>
            <i>/</i>
            <b>{tab}</b>
          </div>
          <TopActions go={go} account={account} signOut={signOut} />
        </header>
        <main className="workspace" id="content">
          {error && (
            <div className="error-banner">
              <ShieldCheck />
              <span>{error}</span>
              <button onClick={() => setError("")}>关闭</button>
            </div>
          )}
          <PageErrorBoundary key={tab}>
            <div className="view active">
              {tab === "我的首页" && (
                <UserHome account={account} go={(page) => go(page as Tab)} />
              )}
              {tab === "健康概览" && <Suspense fallback={<div className="report-loading">正在加载健康概览…</div>}><HealthOverviewPage go={(page) => go(page as Tab)} /></Suspense>}
              {tab === "智能总览" && (
                <Dashboard stats={stats} evaluation={evaluation} go={go} />
              )}
              {tab === "单人规划" && (
                <SinglePlanner
                  users={users}
                  selected={singleSelected}
                  setSelected={changeSingleUser}
                  query={singleQuery}
                  setQuery={setSingleQuery}
                  run={runSingle}
                  loading={loading === "single"}
                  messages={singleMessages}
                  data={singleOut}
                  onDetail={setDetailRecipeId}
                  onReplace={(dish: any) =>
                    runSingle(`把${asText(dish?.name, "这道菜")}换一道，其他菜保持不变`)
                  }
                  onRemoveConstraint={(id: string) =>
                    runSingle("取消这项要求，其他条件保持不变", id)
                  }
                />
              )}
              {tab === "多人宴请" && (
                <GroupPlanner
                  count={participantCount}
                  setCount={changeParticipantCount}
                  query={groupQuery}
                  setQuery={setGroupQuery}
                  run={runGroup}
                  loading={loading === "group"}
                  messages={groupMessages}
                  data={groupOut}
                  onDetail={setDetailRecipeId}
                  onReplace={(dish: any) =>
                    runGroup(`把${asText(dish?.name, "这道菜")}换一道，其他菜保持不变`)
                  }
                  onRemoveConstraint={(id: string) =>
                    runGroup("取消这项要求，其他条件保持不变", id)
                  }
                />
              )}
              {tab === "家庭健康" && <FamilyHealthPage onRecipe={setDetailRecipeId} />}
              {tab === "家庭食材" && <FridgePage />}
              {tab === "我的厨房" && <KitchenPage />}
              {tab === "膳食计划" && <PlanPage onRecipe={setDetailRecipeId} />}
              {tab === "购物清单" && <ShoppingPage />}
              {tab === "我的方案" && <SavedPlansPage />}
              {tab === "我的收藏" && <FavoritesPage onRecipe={setDetailRecipeId} />}
              {tab === "个人档案" && <MyProfilePage />}
              {tab === "营养报告" && <Suspense fallback={<div className="report-loading">正在加载报告中心…</div>}><NutritionReportPage go={(page) => go(page as Tab)} /></Suspense>}
              {tab === "仪表盘" && <AdminDashboardPage />}
              {tab === "健康规则" && <AdminHealthRulesPage />}
              {tab === "场景设置" && <AdminScenariosPage />}
              {tab === "图谱管理" && <AdminGraphPage />}
              {tab === "厨电设备" && <AdminAppliancesPage />}
              {tab === "用户管理" && <AdminUsersPage />}
              {tab === "用户档案" && (
                <Profiles
                  users={users}
                  canManage={account.role === "ADMIN"}
                  onUpdated={(updated) =>
                    setUsers((current) =>
                      current.map((item) =>
                        String(item.id) === String(updated.id) ? updated : item,
                      ),
                    )
                  }
                />
              )}
              {tab === "菜谱管理" && (
                <AdminRecipesPage onRecipe={setDetailRecipeId} />
              )}
              {tab === "系统日志" && <AdminLogsPage />}
              {tab === "菜谱库" && (
                <RecipeLibrary
                  recipes={recipes}
                  total={recipeTotal}
                  page={recipePage}
                  setPage={setRecipePage}
                  query={recipeQuery}
                  setQuery={setRecipeQuery}
                  search={() => {
                    setRecipePage(1);
                    loadRecipes(1);
                  }}
                  loading={loading === "recipes"}
                  onDetail={setDetailRecipeId}
                  canManage={account.role === "ADMIN"}
                />
              )}
              {tab === "评测中心" && <Evaluation data={evaluation} />}
            </div>
          </PageErrorBoundary>
        </main>
      </div>
      {toast && (
        <div className="toast" role="status">
          <CheckCircle2 />
          <span>{toast}</span>
        </div>
      )}
      {detailRecipeId && (
        <RecipeDetailModal
          recipeId={detailRecipeId}
          close={() => setDetailRecipeId("")}
          openGraph={(name) => {
            sessionStorage.setItem("fotile-open-recipe-graph", "1");
            setRecipeQuery(name);
            setDetailRecipeId("");
            go("菜谱库");
          }}
        />
      )}
    </div>
  );
}

function Landing({ enter }: { enter: () => void }) {
  const [visit] = useState(() => Date.now());
  useEffect(() => {
    const receive = (event: MessageEvent) => {
      if (
        event.origin === location.origin &&
        event.data?.type === "fotile-enter-app"
      )
        enter();
    };
    addEventListener("message", receive);
    return () => removeEventListener("message", receive);
  }, [enter]);
  return (
    <main className="home-frame-shell">
      <iframe
        key={visit}
        src={`/home.html?v=${visit}`}
        title="方太膳食智研品牌首页"
      />
    </main>
  );
}
function ViewHead({
  title,
  description,
  badge,
}: {
  title: string;
  description: string;
  badge: string;
}) {
  return (
    <div className="view-head">
      <div>
        <h1>{title}</h1>
        <p>{description}</p>
      </div>
      <span className="head-chip">
        <i />
        {badge}
      </span>
    </div>
  );
}
function TopActions({
  go,
  account,
  signOut,
}: {
  go: (tab: Tab) => void;
  account: Account;
  signOut: () => void;
}) {
  const [open, setOpen] = useState<"search" | "notice" | "account" | null>(
      null,
    ),
    [query, setQuery] = useState("");
  const root = useRef<HTMLDivElement>(null),
    pages: Tab[] =
      account.role === "ADMIN"
        ? [
            "仪表盘",
            "健康规则",
            "场景设置",
            "用户管理",
            "用户档案",
            "菜谱管理",
            "图谱管理",
            "厨电设备",
            "系统日志",
            "评测中心",
          ]
        : [
            "我的首页",
            "单人规划",
            "多人宴请",
            "家庭健康",
            "家庭食材",
            "我的厨房",
            "膳食计划",
            "购物清单",
            "我的方案",
            "我的收藏",
            "个人档案",
            "菜谱库",
          ];
  const results = pages.filter((page) =>
    (page === "菜谱库" ? "菜谱库 菜谱知识库" : page).includes(query.trim()),
  );
  useEffect(() => {
    const close = (event: PointerEvent) => {
        if (root.current && !root.current.contains(event.target as Node))
          setOpen(null);
      },
      escape = (event: KeyboardEvent) =>
        event.key === "Escape" && setOpen(null);
    addEventListener("pointerdown", close);
    addEventListener("keydown", escape);
    return () => {
      removeEventListener("pointerdown", close);
      removeEventListener("keydown", escape);
    };
  }, []);
  const toggle = (next: "search" | "notice" | "account") =>
    setOpen((current) => (current === next ? null : next));
  const navigate = (page: Tab) => {
    go(page);
    setOpen(null);
    setQuery("");
  };
  return (
    <div className="top-actions" ref={root}>
      <button
        className={`icon-btn ${open === "search" ? "active" : ""}`}
        aria-label="全局搜索"
        aria-expanded={open === "search"}
        aria-controls="global-search-panel"
        onClick={() => toggle("search")}
      >
        <Search />
      </button>
      <button
        className={`icon-btn ${open === "notice" ? "active" : ""}`}
        aria-label="消息中心"
        aria-expanded={open === "notice"}
        aria-controls="notice-panel"
        onClick={() => toggle("notice")}
      >
        <Bell />
      </button>
      <button
        className={`avatar-btn ${open === "account" ? "active" : ""}`}
        aria-label="打开账户菜单"
        aria-expanded={open === "account"}
        aria-controls="account-panel"
        onClick={() => toggle("account")}
      >
        {account.username.slice(0, 1).toUpperCase()}
      </button>
      {open && (
        <section
          className={`top-popover ${open}`}
          id={`${open === "search" ? "global-search" : open}-panel`}
          role="dialog"
          aria-label={
            open === "search"
              ? "全局搜索"
              : open === "notice"
                ? "消息中心"
                : "系统菜单"
          }
        >
          <header>
            <b>
              {open === "search"
                ? "搜索功能"
                : open === "notice"
                  ? "消息中心"
                  : "系统菜单"}
            </b>
            <button onClick={() => setOpen(null)} aria-label="关闭">
              <X />
            </button>
          </header>
          {open === "search" && (
            <>
              <label className="global-search">
                <Search />
                <input
                  autoFocus
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                  placeholder="搜索单人规划、菜谱或评测"
                />
              </label>
              <div className="search-results">
                {results.length ? (
                  results.map((page) => (
                    <button key={page} onClick={() => navigate(page)}>
                      <span>{page === "菜谱库" ? "菜谱知识库" : page}</span>
                      <small>打开</small>
                    </button>
                  ))
                ) : (
                  <p>没有匹配功能，请换个关键词。</p>
                )}
              </div>
            </>
          )}
          {open === "notice" && (
            <div className="notice-empty">
              <CheckCircle2 />
              <b>暂无最新消息</b>
              <p>新的系统通知会显示在这里。</p>
            </div>
          )}
          {open === "account" && (
            <div className="account-menu">
              <div>
                <Logo compact />
                <span>
                  <b>{account.username}</b>
                  <small>
                    {account.role === "ADMIN" ? "管理员" : "普通用户"}
                  </small>
                </span>
              </div>
              <button
                onClick={() =>
                  navigate(account.role === "ADMIN" ? "仪表盘" : "个人档案")
                }
              >
                <UserRound />
                账户与档案
              </button>
              <button onClick={() => navigate("首页")}>
                <Home />
                返回品牌首页
              </button>
              <button
                onClick={() => {
                  setOpen(null);
                  signOut();
                }}
              >
                <LogOut />
                退出登录
              </button>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
function Dashboard({
  stats,
  evaluation,
  go,
}: {
  stats: any;
  evaluation: any;
  go: (tab: Tab) => void;
}) {
  const score = observedScore(evaluation),
    safety = toPercent(evaluation?.safety?.hard_constraint_satisfaction_rate);
  return (
    <>
      <ViewHead
        title="今天想吃点什么？"
        description="从我的身体状态和这一餐的想法出发，找到安全、真实又合口味的选择。"
        badge={stats.llm_configured ? "千问引擎在线" : "智能引擎待连接"}
      />
      <article className="hero-strip glass">
        <div>
          <span className="eyebrow">健康 · 美味 · 欢聚</span>
          <h2>照顾好自己，也照顾好一桌人的欢聚。</h2>
          <p>
            智能引擎正在融合真实健康档案与可信菜谱，为你给出可解释、可执行、可追溯的膳食方案。
          </p>
        </div>
        <div className="hero-orb" aria-label="方太膳食智研标志">
          <Logo compact />
          <small>安心膳食规划</small>
        </div>
      </article>
      <div className="stats-grid">
        <Stat
          label="真实菜谱"
          value={stats.recipes ?? "—"}
          detail={`数据有效率 ${toPercent(evaluation?.data_quality?.validity_rate)?.toFixed(1) ?? "未测"}%`}
          icon={<BookOpen />}
        />
        <Stat
          label="健康档案"
          value={stats.users ?? "—"}
          detail="健康约束持续生效"
          icon={<Users />}
        />
        <Stat
          label="过敏违规"
          value={evaluation?.safety?.allergen_violation_count ?? "—"}
          detail={`硬约束满足率 ${safety?.toFixed(1) ?? "未测"}%`}
          icon={<ShieldCheck />}
        />
        <Stat
          label="智能引擎"
          value={stats.llm_configured ? "千问" : "未连接"}
          detail={
            stats.llm_configured ? "千问接口已连接" : "请配置有效访问密钥"
          }
          icon={<Zap />}
        />
      </div>
      <div className="dashboard-grid">
        <article className="panel glass">
          <div className="panel-head">
            <div>
              <h2>最近的膳食旅程</h2>
              <small>跨模块的实时规划记录</small>
            </div>
            <button className="ghost-btn" onClick={() => go("单人规划")}>
              开始规划我的一餐
            </button>
          </div>
          <div className="activity-list">
            <ActivityRow
              icon={<MessageSquare />}
              title="规划即对话"
              detail="单人和多人页面都能连续追加、否定、替换与回滚"
            />
            <ActivityRow
              icon={<Users />}
              title="多人宴请对话模式"
              detail="选择用餐人数，再通过多轮对话描述整桌需求"
            />
            <ActivityRow
              icon={<Database />}
              title="菜谱知识库已就绪"
              detail={`${stats.recipes ?? "—"} 条真实菜谱已完成来源校验`}
            />
          </div>
        </article>
        <article className="panel glass trust-panel">
          <div className="panel-head">
            <div>
              <h2>系统可信度</h2>
              <small>当前已测指标的实际均值</small>
            </div>
            <button className="ghost-btn" onClick={() => go("评测中心")}>
              查看评测
            </button>
          </div>
          <div className="quality-ring">
            <div>
              <strong>{score ?? "—"}</strong>
              <small>已测综合分</small>
            </div>
          </div>
          <div className="legend">
            <span>
              <i className="jade" />
              仅汇总已有测量
            </span>
            <span>
              <i className="gold" />
              不替代正式总分
            </span>
          </div>
        </article>
      </div>
    </>
  );
}
function Stat({
  label,
  value,
  detail,
  icon,
}: {
  label: string;
  value: any;
  detail: string;
  icon: React.ReactNode;
}) {
  return (
    <article className="stat glass">
      <div className="stat-top">
        <span>{label}</span>
        <i>{icon}</i>
      </div>
      <strong>{value}</strong>
      <small>{detail}</small>
      <svg className="spark" viewBox="0 0 70 27" aria-hidden="true">
        <path d="M2 23C14 20 13 12 24 16S37 19 45 8s12-1 23-6" />
      </svg>
    </article>
  );
}
function ActivityRow({
  icon,
  title,
  detail,
}: {
  icon: React.ReactNode;
  title: string;
  detail: string;
}) {
  return (
    <div className="activity-row">
      <i>{icon}</i>
      <div>
        <b>{title}</b>
        <p>{detail}</p>
      </div>
      <time>刚刚</time>
    </div>
  );
}

function UserChoice({ users }: { users: User[] }) {
  const user = users[0];
  return (
    <div className="planner-profile-summary">
      <HeartPulse />
      <span>
        <b>
          {user ? `${user.性别} · ${user.年龄} 岁` : "正在读取我的健康档案"}
        </b>
        <small>
          {user
            ? `健康状态：${user.特殊人群.join("、") || "普通健康"}；需要避开：${user.过敏食材.join("、") || "无"}`
            : "稍候片刻"}
        </small>
      </span>
    </div>
  );
}
function LoadingMask({ show, label }: { show: boolean; label: string }) {
  return show ? (
    <div className="loading-mask">
      <div>
        <i className="loader" />
        <b>{label}</b>
        <small>正在结合你的情况认真挑选</small>
      </div>
    </div>
  ) : null;
}
function SinglePlanner(p: any) {
  const suggestions = asList(p.data?.suggestions).length
    ? p.data.suggestions
    : ["今天想吃得清淡一点", "用冰箱现有食材做饭", "再简单一点", "回到上一版"];
  return (
    <>
      <ViewHead
        title="安排我的这一餐"
        description="说说今天想吃什么，也可以在对话中继续换菜、补充要求或回到上一版。"
        badge="我的健康档案已生效"
      />
      <div className="chat-layout planner-layout">
        <PlanningChat
          context={
            <div className="chat-user">
              <div>
                <b>我的健康边界</b>
                <small>本次推荐只使用当前账号的档案</small>
              </div>
              <UserChoice users={asList(p.users)} />
            </div>
          }
          messages={p.messages}
          loading={p.loading}
          query={p.query}
          setQuery={p.setQuery}
          run={p.run}
          welcomeTitle="今天想吃点什么？"
          welcomeText="我会结合你的健康情况、忌口、现有食材和时间来安排。"
          placeholder="例如：今晚清淡一点，半小时内能做好…"
          quick={suggestions}
        />
        <ConversationBoard
          data={p.data}
          onDetail={p.onDetail}
          onReplace={p.onReplace}
          onRemoveConstraint={p.onRemoveConstraint}
        />
      </div>
    </>
  );
}
function GroupPlanner(p: any) {
  const suggestions = asList(p.data?.suggestions).length
    ? p.data.suggestions
    : [
        "有小孩，别做辣的",
        "大部分食材尽量共用",
        "换一道清淡的",
        "整套重新安排",
      ];
  return (
    <>
      <ViewHead
        title="多人宴请规划"
        description="选择用餐人数，再告诉我口味、主菜和时间，我来协调一桌菜的搭配。"
        badge="整桌搭配已统一考虑"
      />
      <div className="chat-layout planner-layout">
        <PlanningChat
          context={
            <div className="group-chat-context">
              <div>
                <b>这桌有多少人</b>
                <small>调整人数后会重新开始一桌计划</small>
              </div>
              <label className="planner-select group-count-select">
                <span>用餐人数</span>
                <select
                  value={p.count}
                  onChange={(event) => p.setCount(Number(event.target.value))}
                >
                  {Array.from({ length: 30 }, (_, index) => index + 1).map(
                    (count) => (
                      <option key={count} value={count}>
                        {count} 人
                      </option>
                    ),
                  )}
                </select>
              </label>
            </div>
          }
          messages={p.messages}
          loading={p.loading}
          query={p.query}
          setQuery={p.setQuery}
          run={p.run}
          welcomeTitle={`安排一桌 ${p.count} 人的饭`}
          welcomeText="可以告诉我谁不吃什么、喜欢什么口味、想用哪些主菜，以及多久需要上桌。"
          placeholder="例如：六个人，一人不吃辣，主菜想吃鱼，45分钟内…"
          quick={suggestions}
        />
        <ConversationBoard
          data={p.data}
          onDetail={p.onDetail}
          onReplace={p.onReplace}
          onRemoveConstraint={p.onRemoveConstraint}
        />
      </div>
    </>
  );
}
function ResultPanel({
  data,
  loading,
  loadingLabel,
  title,
  subtitle,
  group = false,
}: {
  data: any;
  loading: boolean;
  loadingLabel: string;
  title: string;
  subtitle: string;
  group?: boolean;
}) {
  return (
    <article className="result-panel glass">
      <LoadingMask show={loading} label={loadingLabel} />
      {!data && !loading ? (
        <div className="empty-state">
          <Utensils />
          <h2>
            {group ? "一桌人，也可以各得其所" : "让智能助手为这一餐认真想一想"}
          </h2>
          <p>
            {group
              ? "输入人数并描述宴请情境，系统会从对话中提取口味、忌口、时间与食材要求。"
              : "选择我的健康档案并说出膳食需求后，这里将展示推荐理由、健康适配与真实菜谱来源。"}
          </p>
        </div>
      ) : (
        data && (
          <div className="result-content">
            <div className="result-top">
              <div>
                <h2>{title}</h2>
                <p>{subtitle}</p>
              </div>
              <div className="validation">
                <span>硬约束 ✓</span>
                <span>真实性 ✓</span>
                {data.menu_structure?.summary && (
                  <span>{asText(data.menu_structure.summary)}</span>
                )}
                {group && (
                  <span>{Number(data.participant_count) || 0} 人规模 ✓</span>
                )}
              </div>
            </div>
            <div className="result-summary">
              {group && <b>多人宴请规划 · </b>}
              {asText(data.explanation, "菜单已通过安全与真实性校验。")}
            </div>
            <div className="dish-grid">
              {asList(data.menu).map((dish: any, index: number) => (
                <DishCard
                  dish={dish}
                  index={index}
                  key={asText(dish.recipe_id, String(index))}
                />
              ))}
            </div>
          </div>
        )
      )}
    </article>
  );
}
function DishCard({ dish, index }: { dish: any; index: number }) {
  return (
    <article
      className="dish-card"
      style={{ "--delay": `${index * 55}ms` } as React.CSSProperties}
    >
      <i className="dish-number">{String(index + 1).padStart(2, "0")}</i>
      <h3>{asText(dish.name, "未命名菜品")}</h3>
      <p>{joinText(dish.ingredients)}</p>
      <div className="dish-meta">
        {dish.course_label && (
          <span className="course-tag">{asText(dish.course_label)}</span>
        )}
        <span>
          <Clock3 /> {Number(dish.estimated_minutes) || 0} 分钟
        </span>
        {asList(dish.health_adaptation)
          .slice(0, 1)
          .map((x: any) => (
            <span className="health" key={asText(x)}>
              {asText(x)}
            </span>
          ))}
      </div>
      <footer>
        <span>安全与真实性校验 ✓</span>
        <span>来源行 {dish.provenance?.source_row ?? "—"}</span>
      </footer>
    </article>
  );
}

function PlanningChat(p: any) {
  const messagesRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const node = messagesRef.current;
    if (node) node.scrollTo({ top: node.scrollHeight, behavior: "smooth" });
  }, [p.messages, p.loading]);
  return (
    <article className="chat-panel glass" aria-busy={Boolean(p.loading)}>
      {p.context}
      <div className="messages" ref={messagesRef}>
        {asList(p.messages).length === 0 ? (
          <div className="chat-welcome">
            <MessageSquare />
            <h2>{p.welcomeTitle}</h2>
            <p>{p.welcomeText}</p>
          </div>
        ) : (
          asList(p.messages).map((m: Message, i: number) => (
            <div
              className={`message ${m.role === "user" ? "user" : "assistant"}`}
              key={`${m.role}-${i}`}
            >
              {asText(m.text, "菜单已更新。")}
            </div>
          ))
        )}
        {p.loading && (
          <div className="message assistant typing" aria-label="正在分析">
            <i />
            <i />
            <i />
          </div>
        )}
      </div>
      <div className="quick-row" aria-label="你还可以这样说">
        {asList(p.quick)
          .slice(0, 4)
          .map((x: any) => (
            <button key={asText(x)} onClick={() => p.setQuery(asText(x))}>
              {asText(x)}
            </button>
          ))}
      </div>
      <div className="composer">
        <textarea
          value={asText(p.query)}
          onChange={(e) => p.setQuery(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              p.run();
            }
          }}
          placeholder={p.placeholder}
        />
        <button
          className="send"
          onClick={p.run}
          disabled={p.loading || !asText(p.query).trim()}
          aria-label="发送消息"
        >
          <Send />
        </button>
      </div>
    </article>
  );
}
function ConversationBoard({ data, onDetail, onReplace, onRemoveConstraint }: any) {
  if (!data)
    return (
      <article className="menu-board glass">
        <div className="board-head">
          <div>
            <h2>当前菜单</h2>
            <p>确定合适的菜会尽量保留，只调整真正需要变化的部分</p>
          </div>
        </div>
        <div className="empty-board">
          <Utensils />
          <h3>从一句话开始</h3>
          <p>告诉我餐次、口味、时间或现有食材，菜单会在这里出现。</p>
        </div>
      </article>
    );
  const balance = data.group_analysis?.dish_balance;
  const methods = asList(balance?.cooking_methods)
    .map((value) => asText(value))
    .filter(Boolean)
    .join("、");
  const requirementLabels: Record<string, string> = {
    MEAL_TYPE: "餐次",
    TIME_LIMIT: "制作时间",
    MAX_DISH_TIME: "单道用时",
    MAX_TOTAL_TIME: "整餐用时",
    SWEETNESS: "甜度",
    TASTE: "口味",
    INGREDIENT: "食材",
    EXCLUDE_INGREDIENT: "避开食材",
    STYLE: "用餐偏好",
    HEALTH_GOAL: "健康目标",
    DISH_COUNT: "菜品数量",
  };
  return (
    <article className="menu-board glass">
      <div className="board-head">
        <div>
          <h2>当前菜单</h2>
          <p>每道菜都来自真实菜谱，并经过健康与忌口检查</p>
        </div>
        <span>第 {Number(data.menu_version) || 1} 版</span>
      </div>
      {asList(data.effective_constraints).length > 0 && (
        <section className="friendly-requirements">
          <b>这一餐要照顾</b>
          <div>
            {asList(data.effective_constraints)
              .slice(0, 8)
              .map((item: any, index: number) => (
                <span key={asText(item?.constraint_id, `${asText(item?.type)}-${index}`)}>
                  <i>
                    {item?.label
                      ? asText(item.label)
                      : `${requirementLabels[asText(item?.type)] || "用餐要求"}：${asText(
                          item?.value ?? item?.target,
                          "已记录",
                        )}`}
                  </i>
                  {item?.constraint_id && item?.removable && (
                    <button
                      type="button"
                      onClick={() => onRemoveConstraint?.(asText(item.constraint_id))}
                      aria-label={`取消要求：${asText(item.label ?? item.value, "这项要求")}`}
                      title="取消这项要求"
                    >
                      ×
                    </button>
                  )}
                </span>
              ))}
          </div>
        </section>
      )}
      {balance && (
        <div className="group-balance">
          <div>
            <b>{Number(data.participant_count) || 0} 人</b>
            <span>用餐人数</span>
          </div>
          <div>
            <b>{asText(balance.meat_vegetable_ratio, "—")}</b>
            <span>荤菜 : 素菜</span>
          </div>
          <div>
            <b>{asText(balance.hot_cold_ratio, "—")}</b>
            <span>
              热菜 : 冷菜
              {Number(balance.temperature_unknown_count) > 0
                ? ` · ${Number(balance.temperature_unknown_count)} 道待确认`
                : ""}
            </span>
          </div>
          <div title={methods}>
            <b>{Number(balance.cooking_method_diversity) || 0}</b>
            <span>烹饪方式</span>
          </div>
        </div>
      )}
      {asList(data.conflicts).length > 0 && (
        <div className="conflict-box">
          你刚刚的要求存在冲突，我会先守住过敏和忌口边界，再请你确认可放宽的偏好。
        </div>
      )}
      <div className="menu-list product-menu-list">
        {asList(data.current_menu).map((dish: any, index: number) => (
          <article
            className="menu-dish product-menu-dish"
            key={asText(dish?.recipe_id, String(index))}
            style={{ "--delay": `${index * 55}ms` } as React.CSSProperties}
          >
            <img
              src={
                dish.image?.url ||
                "/assets/images/recipes/recipe-placeholder.svg"
              }
              alt={`${asText(dish?.name)}成品图`}
            />
            <div>
              <h3>{asText(dish?.name, "未命名菜品")}</h3>
              <p>
                {asText(dish.recommendation_reason) ||
                  joinText(dish?.ingredients)}
              </p>
              <div className="readiness-line">
                <i
                  style={{
                    width: `${Math.round(Number(dish.ingredient_readiness?.completion_ratio || 0) * 100)}%`,
                  }}
                />
                <span>
                  {dish.ingredient_readiness?.summary || "查看所需食材"}
                </span>
              </div>
              <footer>
                <span>
                  {Number(dish?.estimated_minutes) || 0} 分钟 ·{" "}
                  {asText(dish.difficulty, "难度适中")}
                </span>
                <div className="menu-dish-actions">
                  <button onClick={() => onReplace?.(dish)}>换一道</button>
                  <button onClick={() => onDetail?.(dish.recipe_id)}>
                    查看食材与做法
                  </button>
                </div>
              </footer>
            </div>
          </article>
        ))}
      </div>
    </article>
  );
}

function Profiles({
  users,
  onUpdated,
  canManage,
}: {
  users: User[];
  onUpdated: (user: User) => void;
  canManage: boolean;
}) {
  const [query, setQuery] = useState(""),
    [mode, setMode] = useState<"list" | "graph">("list"),
    [graphRefresh, setGraphRefresh] = useState(0),
    [editing, setEditing] = useState<any>(null),
    [profileMessage, setProfileMessage] = useState("");
  const editorRef = useRef<HTMLFormElement>(null);
  useEffect(() => {
    if (!editing) return;
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    document.body.classList.add("modal-open");
    const frame = requestAnimationFrame(() => editorRef.current?.querySelector<HTMLInputElement>("input")?.focus());
    return () => {
      cancelAnimationFrame(frame);
      document.body.classList.remove("modal-open");
      previousFocus?.focus();
    };
  }, [editing?.id]);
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
  const list = users.filter((user) => JSON.stringify(user).includes(query));
  const search = () =>
    mode === "graph" && setGraphRefresh((value) => value + 1);
  const editProfile = (user: User) =>
    setEditing({
      ...user,
      特殊人群: user.特殊人群.join("、"),
      过敏食材: user.过敏食材.join("、"),
      健康需求: user.健康需求.join("、"),
    });
  const saveProfile = async (event: React.FormEvent) => {
    event.preventDefault();
    const split = (value: string) =>
      value
        .split(/[、,，]/)
        .map((item) => item.trim())
        .filter(Boolean);
    const data = {
      性别: editing.性别,
      年龄: Number(editing.年龄),
      BMI: Number(editing.BMI),
      身高_cm: editing.身高_cm ? Number(editing.身高_cm) : null,
      体重_kg: editing.体重_kg ? Number(editing.体重_kg) : null,
      劳动强度: editing.劳动强度 || "",
      口味偏好: editing.口味偏好 || "",
      特殊人群: split(editing.特殊人群 || ""),
      过敏食材: split(editing.过敏食材 || ""),
      健康需求: split(editing.健康需求 || ""),
    };
    try {
      const updated = await api<User>(`/api/v1/admin/profiles/${editing.id}`, {
        method: "PATCH",
        body: JSON.stringify({ data }),
      });
      onUpdated(updated);
      setEditing(null);
      setProfileMessage("健康档案已更新，后续推荐会立即使用新信息");
      setGraphRefresh((value) => value + 1);
    } catch (reason) {
      setProfileMessage(reason instanceof Error ? reason.message : "保存失败");
    }
  };
  return (
    <>
      <ViewHead
        title="用户健康档案"
        description="在完整档案与 Neo4j 健康关系图谱之间切换，理解身体状态、忌口、目标与体检指标的关联。"
        badge={
          mode === "list"
            ? `${users.length} 份真实档案已载入`
            : "Neo4j 健康图谱"
        }
      />
      <div
        className="library-mode"
        role="group"
        aria-label="用户健康档案显示模式"
      >
        <button
          className={mode === "list" ? "active" : ""}
          aria-pressed={mode === "list"}
          onClick={() => setMode("list")}
        >
          <List />
          档案列表
        </button>
        <button
          className={mode === "graph" ? "active" : ""}
          aria-pressed={mode === "graph"}
          onClick={() => {
            setMode("graph");
            setGraphRefresh((value) => value + 1);
          }}
        >
          <Network />
          健康知识图谱
        </button>
      </div>
      <div className="toolbar">
        <div className="searchbox">
          <Search />
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={(event) => event.key === "Enter" && search()}
            placeholder={
              mode === "list"
                ? "搜索用户、健康目标或过敏食材"
                : "输入用户编号、健康状态、目标或过敏食材"
            }
          />
        </div>
        <button className="filter-btn" onClick={search}>
          {mode === "graph" ? <Search /> : <SlidersHorizontal />}
          {mode === "graph" ? "探索图谱" : "实时筛选"}
        </button>
        <span className="total-count">共 {users.length} 份</span>
      </div>
      {profileMessage && (
        <div className="gentle-message" role="status">
          {profileMessage}
        </div>
      )}
      {mode === "list" ? (
        <div className="profiles-grid">
          {list.map((user, index) => (
            <article
              className="profile glass"
              key={user.id}
              style={{ "--delay": `${index * 40}ms` } as React.CSSProperties}
            >
              <div className="profile-head">
                <div>
                  <span className="profile-avatar">
                    <img
                      src={`/assets/images/avatars/user-${String(user.id).padStart(2, "0")}.jpg`}
                      alt={`用户 ${user.id} 的头像`}
                      width="48"
                      height="48"
                      loading="lazy"
                    />
                  </span>
                  <span>
                    <h2>
                      用户 {user.id} · {user.性别}
                    </h2>
                    <small>
                      {user.年龄} 岁 · 身体质量指数 {user.BMI}
                    </small>
                  </span>
                </div>
                <em>{user.口味偏好 || "家常"}</em>
              </div>
              <div className="health-line">
                <i
                  style={{ width: `${Math.min(98, 72 + (index % 5) * 5)}%` }}
                />
              </div>
              <div className="profile-data">
                <div>
                  <b>{user.BMI}</b>
                  <span>身体质量指数</span>
                </div>
                <div>
                  <b>{user.特殊人群.length || 0}</b>
                  <span>健康状态</span>
                </div>
                <div>
                  <b>{user.过敏食材.length || 0}</b>
                  <span>过敏项</span>
                </div>
              </div>
              <p>
                特殊：{user.特殊人群.join("、") || "无"}
                <br />
                <strong>过敏：{user.过敏食材.join("、") || "无"}</strong>
                <br />
                目标：{user.健康需求.join("、") || "均衡饮食"}
              </p>
              <button
                className="profile-edit"
                onClick={() => editProfile(user)}
              >
                <SlidersHorizontal />
                编辑健康档案
              </button>
            </article>
          ))}
        </div>
      ) : (
        <ProfileKnowledgeGraphPanel query={query} refreshKey={graphRefresh} canManage={canManage} />
      )}
      {editing && createPortal(
        <div
          className="editor-backdrop"
          role="dialog"
          aria-modal="true"
          aria-labelledby="profile-editor-title"
          onKeyDown={handleEditorKeyDown}
          onMouseDown={(event) =>
            event.target === event.currentTarget && closeEditor()
          }
        >
          <form ref={editorRef} className="profile-editor product-card" onSubmit={saveProfile}>
            <button
              type="button"
              className="modal-close"
              onClick={closeEditor}
              aria-label="关闭"
            >
              <X />
            </button>
            <h2 id="profile-editor-title">编辑用户 {editing.id} 的健康档案</h2>
            <div className="editor-fields">
              {[
                ["性别", "性别", "text"],
                ["年龄", "年龄", "number"],
                ["BMI", "身体质量指数", "number"],
                ["身高_cm", "身高（厘米）", "number"],
                ["体重_kg", "体重（千克）", "number"],
                ["劳动强度", "劳动强度", "text"],
                ["口味偏好", "口味偏好", "text"],
                ["特殊人群", "健康状态（顿号分隔）", "text"],
                ["过敏食材", "过敏食材（顿号分隔）", "text"],
                ["健康需求", "健康目标（顿号分隔）", "text"],
              ].map(([field, label, type]) => (
                <label key={field}>
                  <span>{label}</span>
                  <input
                    type={type}
                    step={field === "BMI" ? "0.1" : undefined}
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
              <button>保存档案</button>
            </footer>
          </form>
        </div>,
        document.body,
      )}
    </>
  );
}
const graphTypeLabels: Record<GraphNodeType, string> = {
  recipe: "菜谱",
  ingredient: "食材",
  tag: "标签",
  method: "烹饪方式",
  source: "数据来源",
  profile: "用户档案",
  health_status: "健康状态",
  allergen: "过敏食材",
  health_goal: "健康目标",
  taste: "口味偏好",
  metric: "体检指标",
  profile_attribute: "档案属性",
  meal_type: "适用餐次",
  population: "适宜人群",
  nutrition_role: "营养角色",
  entity: "关联实体",
};
const graphPropertyLabels: Record<string, string> = {
  recipe_id: "菜谱 ID",
  profile_id: "档案 ID",
  estimated_minutes: "预计用时",
  source_row: "来源行",
  ingredients: "食材",
  category: "属性类型",
  name: "名称",
  value: "指标值",
  gender: "性别",
  age: "年龄",
  bmi: "BMI",
  height_cm: "身高（cm）",
  weight_kg: "体重（kg）",
  activity_level: "劳动强度",
  pregnancy_stage: "孕周期",
};

function hashAngle(value: string) {
  let hash = 0;
  for (let index = 0; index < value.length; index++)
    hash = (hash * 31 + value.charCodeAt(index)) >>> 0;
  return ((hash % 360) * Math.PI) / 180;
}
const clamp = (value: number, min: number, max: number) =>
  Math.max(min, Math.min(max, value));
const isGraphPrimary = (node: GraphNode) =>
  node.type === "recipe" || node.type === "profile";
function clampGraphTransform(value: { x: number; y: number; k: number }) {
  const k = clamp(value.k, 0.55, 2.4),
    centerX = (1000 - 1000 * k) / 2,
    centerY = (630 - 630 * k) / 2;
  if (k <= 1)
    return {
      x: clamp(value.x, centerX - 75, centerX + 75),
      y: clamp(value.y, centerY - 55, centerY + 55),
      k,
    };
  return {
    x: clamp(value.x, 1000 - 1000 * k - 90, 90),
    y: clamp(value.y, 630 - 630 * k - 70, 70),
    k,
  };
}
function buildGraphPositions(data: GraphPayload): Record<string, GraphPoint> {
  const positions: Record<string, GraphPoint> = {},
    anchors: Record<string, GraphPoint> = {},
    primary = data.nodes.filter(isGraphPrimary),
    columns = Math.max(1, Math.ceil(Math.sqrt(primary.length * 1.25))),
    rows = Math.ceil(primary.length / columns);
  primary.forEach((node, index) => {
    const column = index % columns,
      row = Math.floor(index / columns),
      x = columns === 1 ? 500 : 130 + (column * 740) / (columns - 1),
      y = rows === 1 ? 315 : 105 + (row * 410) / (rows - 1);
    positions[node.id] = anchors[node.id] = { x, y };
  });
  data.nodes
    .filter((node) => !isGraphPrimary(node))
    .forEach((node) => {
      const linked = data.edges
          .filter((edge) => edge.target === node.id)
          .map((edge) => positions[edge.source])
          .filter(Boolean),
        anchor = linked.length
          ? linked.reduce(
              (sum, point) => ({
                x: sum.x + point.x / linked.length,
                y: sum.y + point.y / linked.length,
              }),
              { x: 0, y: 0 },
            )
          : { x: 500, y: 315 },
        angle = hashAngle(node.id),
        distance = ["ingredient", "health_status", "allergen"].includes(
          node.type,
        )
          ? 58
          : [
                "tag",
                "health_goal",
                "taste",
                "meal_type",
                "nutrition_role",
              ].includes(node.type)
            ? 76
            : ["method", "metric"].includes(node.type)
              ? 91
              : 108;
      positions[node.id] = anchors[node.id] = {
        x: clamp(anchor.x + Math.cos(angle) * distance, 45, 955),
        y: clamp(anchor.y + Math.sin(angle) * distance, 45, 565),
      };
    });
  const movable = data.nodes.filter((node) => !isGraphPrimary(node));
  for (let iteration = 0; iteration < 70; iteration++) {
    for (let left = 0; left < data.nodes.length; left++)
      for (let right = left + 1; right < data.nodes.length; right++) {
        const a = data.nodes[left],
          b = data.nodes[right],
          pa = positions[a.id],
          pb = positions[b.id];
        if (!pa || !pb) continue;
        let dx = pb.x - pa.x,
          dy = pb.y - pa.y,
          distance = Math.hypot(dx, dy);
        if (distance < 0.01) {
          const angle = hashAngle(a.id + b.id);
          dx = Math.cos(angle);
          dy = Math.sin(angle);
          distance = 1;
        }
        const minimum =
          isGraphPrimary(a) && isGraphPrimary(b)
            ? 90
            : isGraphPrimary(a) || isGraphPrimary(b)
              ? 44
              : 25;
        if (distance >= minimum) continue;
        const push = (minimum - distance) / distance,
          moveA = !isGraphPrimary(a),
          moveB = !isGraphPrimary(b);
        if (moveA) {
          pa.x -= dx * push * (moveB ? 0.5 : 1);
          pa.y -= dy * push * (moveB ? 0.5 : 1);
        }
        if (moveB) {
          pb.x += dx * push * (moveA ? 0.5 : 1);
          pb.y += dy * push * (moveA ? 0.5 : 1);
        }
      }
    movable.forEach((node) => {
      const point = positions[node.id],
        anchor = anchors[node.id];
      point.x = clamp(point.x + (anchor.x - point.x) * 0.025, 42, 958);
      point.y = clamp(point.y + (anchor.y - point.y) * 0.025, 42, 562);
    });
  }
  return positions;
}

function GraphNodeShape({ node }: { node: GraphNode }) {
  if (node.type === "recipe") return <circle r="18" />;
  if (node.type === "profile")
    return <path d="M0-20 17-10 17 10 0 20-17 10-17-10Z" />;
  if (node.type === "tag")
    return <rect x="-8" y="-8" width="16" height="16" rx="4" />;
  if (node.type === "method") return <polygon points="0,-10 10,0 0,10 -10,0" />;
  if (node.type === "source")
    return <rect x="-10" y="-7" width="20" height="14" rx="7" />;
  if (node.type === "allergen") return <polygon points="0,-10 10,8 -10,8" />;
  if (node.type === "health_goal")
    return <rect x="-11" y="-7" width="22" height="14" rx="7" />;
  if (node.type === "metric") return <polygon points="0,-10 10,0 0,10 -10,0" />;
  if (node.type === "profile_attribute")
    return <rect x="-9" y="-7" width="18" height="14" rx="3" />;
  if (node.type === "meal_type")
    return <rect x="-11" y="-7" width="22" height="14" rx="7" />;
  if (node.type === "nutrition_role")
    return <path d="M0-10 9-3 6 9H-6L-9-3Z" />;
  if (node.type === "population")
    return <rect x="-9" y="-9" width="18" height="18" rx="9" />;
  return <circle r="8" />;
}

function KnowledgeGraphCanvas({
  data,
  relation,
  selectedId,
  setSelectedId,
}: {
  data: GraphPayload;
  relation: string;
  selectedId: string;
  setSelectedId: (id: string) => void;
}) {
  const svgRef = useRef<SVGSVGElement>(null),
    dragRef = useRef<any>(null);
  const [positions, setPositions] = useState<Record<string, GraphPoint>>(() =>
    buildGraphPositions(data),
  );
  const [transform, setTransform] = useState({ x: 0, y: 0, k: 1 });
  useEffect(() => {
    setPositions(buildGraphPositions(data));
    setTransform({ x: 0, y: 0, k: 1 });
  }, [data]);
  useEffect(() => {
    const svg = svgRef.current;
    if (!svg) return;
    const handleWheel = (event: WheelEvent) => {
      event.preventDefault();
      event.stopPropagation();
      const rect = svg.getBoundingClientRect(),
        screenX = ((event.clientX - rect.left) * 1000) / rect.width,
        screenY = ((event.clientY - rect.top) * 630) / rect.height;
      setTransform((old) => {
        const next = clamp(old.k * (event.deltaY > 0 ? 0.88 : 1.12), 0.55, 2.4),
          worldX = (screenX - old.x) / old.k,
          worldY = (screenY - old.y) / old.k;
        return clampGraphTransform({
          x: screenX - worldX * next,
          y: screenY - worldY * next,
          k: next,
        });
      });
    };
    svg.addEventListener("wheel", handleWheel, { passive: false });
    return () => svg.removeEventListener("wheel", handleWheel);
  }, []);
  const edges =
      relation === "ALL"
        ? data.edges
        : data.edges.filter((edge) => edge.type === relation),
    visibleIds = new Set<string>(
      data.nodes.filter(isGraphPrimary).map((node) => node.id),
    );
  edges.forEach((edge) => {
    visibleIds.add(edge.source);
    visibleIds.add(edge.target);
  });
  const nodes = data.nodes.filter((node) => visibleIds.has(node.id));
  const graphPoint = (clientX: number, clientY: number) => {
    const rect = svgRef.current!.getBoundingClientRect(),
      screen = {
        x: ((clientX - rect.left) * 1000) / rect.width,
        y: ((clientY - rect.top) * 630) / rect.height,
      };
    return {
      x: (screen.x - transform.x) / transform.k,
      y: (screen.y - transform.y) / transform.k,
      screen,
    };
  };
  const beginPan = (event: React.PointerEvent<SVGRectElement>) => {
    svgRef.current?.setPointerCapture(event.pointerId);
    dragRef.current = {
      kind: "pan",
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      origin: { ...transform },
    };
  };
  const beginNodeDrag = (
    event: React.PointerEvent<SVGGElement>,
    id: string,
  ) => {
    event.stopPropagation();
    svgRef.current?.setPointerCapture(event.pointerId);
    const point = graphPoint(event.clientX, event.clientY);
    dragRef.current = {
      kind: "node",
      pointerId: event.pointerId,
      id,
      offsetX: point.x - (positions[id]?.x || 0),
      offsetY: point.y - (positions[id]?.y || 0),
    };
    setSelectedId(id);
  };
  const move = (event: React.PointerEvent<SVGSVGElement>) => {
    const drag = dragRef.current;
    if (!drag) return;
    if (drag.kind === "pan") {
      const rect = svgRef.current!.getBoundingClientRect();
      setTransform(
        clampGraphTransform({
          ...drag.origin,
          x:
            drag.origin.x + ((event.clientX - drag.startX) * 1000) / rect.width,
          y:
            drag.origin.y + ((event.clientY - drag.startY) * 630) / rect.height,
        }),
      );
    } else {
      const point = graphPoint(event.clientX, event.clientY);
      setPositions((old) => ({
        ...old,
        [drag.id]: {
          x: clamp(point.x - drag.offsetX, 44, 956),
          y: clamp(point.y - drag.offsetY, 44, 556),
        },
      }));
    }
  };
  const end = (event: React.PointerEvent<SVGSVGElement>) => {
    if (dragRef.current?.pointerId === event.pointerId) {
      svgRef.current?.releasePointerCapture(event.pointerId);
      dragRef.current = null;
    }
  };
  const zoom = (factor: number) =>
    setTransform((old) => {
      const next = clamp(old.k * factor, 0.55, 2.4),
        scale = next / old.k;
      return clampGraphTransform({
        x: 500 - (500 - old.x) * scale,
        y: 315 - (315 - old.y) * scale,
        k: next,
      });
    });
  const keyboardMove = (
    event: React.KeyboardEvent<SVGGElement>,
    id: string,
  ) => {
    const delta: Record<string, GraphPoint> = {
        ArrowLeft: { x: -14, y: 0 },
        ArrowRight: { x: 14, y: 0 },
        ArrowUp: { x: 0, y: -14 },
        ArrowDown: { x: 0, y: 14 },
      },
      step = delta[event.key];
    if (step) {
      event.preventDefault();
      setPositions((old) => {
        const point = old[id] || { x: 500, y: 315 };
        return {
          ...old,
          [id]: {
            x: clamp(point.x + step.x, 44, 956),
            y: clamp(point.y + step.y, 44, 556),
          },
        };
      });
    } else if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      setSelectedId(id);
    }
  };
  return (
    <div className="graph-stage">
      <div className="graph-controls" aria-label="图谱视图控制">
        <button onClick={() => zoom(1.18)} aria-label="放大图谱">
          <ZoomIn />
        </button>
        <button onClick={() => zoom(0.84)} aria-label="缩小图谱">
          <ZoomOut />
        </button>
        <button
          onClick={() => {
            setTransform({ x: 0, y: 0, k: 1 });
            setPositions(buildGraphPositions(data));
          }}
          aria-label="重置图谱位置"
        >
          <RotateCcw />
        </button>
      </div>
      <svg
        ref={svgRef}
        className="knowledge-graph"
        viewBox="0 0 1000 630"
        role="group"
        aria-label={`${data.nodes.some((node) => node.type === "profile") ? "用户健康" : "菜谱"}知识图谱，当前显示 ${nodes.length} 个节点和 ${edges.length} 条关系`}
        onPointerMove={move}
        onPointerUp={end}
        onPointerCancel={end}
      >
        <defs>
          <filter id="graphGlow">
            <feGaussianBlur stdDeviation="4" result="blur" />
            <feMerge>
              <feMergeNode in="blur" />
              <feMergeNode in="SourceGraphic" />
            </feMerge>
          </filter>
        </defs>
        <rect
          className="graph-hit-area"
          width="1000"
          height="630"
          onPointerDown={beginPan}
        />
        <g
          transform={`translate(${transform.x} ${transform.y}) scale(${transform.k})`}
        >
          {edges.map((edge) => {
            const source = positions[edge.source],
              target = positions[edge.target];
            return source && target ? (
              <line
                key={edge.id}
                className={`graph-edge ${edge.type.toLowerCase()}`}
                x1={source.x}
                y1={source.y}
                x2={target.x}
                y2={target.y}
              >
                <title>{edge.label}</title>
              </line>
            ) : null;
          })}
          {nodes.map((node) => {
            const point = positions[node.id] || { x: 500, y: 315 },
              selected = node.id === selectedId,
              primary = isGraphPrimary(node);
            return (
              <g
                key={node.id}
                transform={`translate(${point.x} ${point.y})`}
                className={`graph-node ${node.type} ${selected ? "selected" : ""}`}
                role="button"
                tabIndex={0}
                aria-label={`${graphTypeLabels[node.type]}：${node.label}；方向键可移动节点`}
                aria-pressed={selected}
                onPointerDown={(event) => beginNodeDrag(event, node.id)}
                onClick={() => setSelectedId(node.id)}
                onKeyDown={(event) => keyboardMove(event, node.id)}
              >
                <GraphNodeShape node={node} />
                <title>
                  {graphTypeLabels[node.type]}：${node.label}
                </title>
                {(primary || selected) && (
                  <text y={primary ? 36 : 25} textAnchor="middle">
                    {node.label.length > 12
                      ? node.label.slice(0, 12) + "…"
                      : node.label}
                  </text>
                )}
              </g>
            );
          })}
        </g>
      </svg>
    </div>
  );
}

function GraphDetail({
  data,
  selectedId,
  setSelectedId,
  onOpenRecipe,
}: {
  data: GraphPayload;
  selectedId: string;
  setSelectedId: (id: string) => void;
  onOpenRecipe?: (recipeId: string) => void;
}) {
  const selected =
      data.nodes.find((node) => node.id === selectedId) ||
      data.nodes.find(isGraphPrimary),
    connections = selected
      ? data.edges.filter(
          (edge) => edge.source === selected.id || edge.target === selected.id,
        )
      : [];
  if (!selected)
    return (
      <aside className="graph-detail">
        <Network />
        <h3>从关系中探索数据</h3>
        <p>搜索关键词，图谱会从 Neo4j 读取对应的局部关系网络。</p>
      </aside>
    );
  return (
    <aside className="graph-detail">
      <span className={`graph-kind ${selected.type}`}>
        {graphTypeLabels[selected.type]}
      </span>
      <h3>{selected.label}</h3>
      {selected.type === "recipe" && selected.properties?.recipe_id && onOpenRecipe && (
        <button
          className="graph-open-recipe"
          onClick={() => onOpenRecipe(asText(selected.properties.recipe_id))}
        >
          <BookOpen />查看完整菜谱
        </button>
      )}
      <div className="graph-properties">
        {Object.entries(selected.properties || {})
          .filter(
            ([, value]) =>
              value !== null && value !== undefined && value !== "",
          )
          .map(([key, value]) => (
            <div key={key}>
              <span>{graphPropertyLabels[key] || key}</span>
              <b>
                {Array.isArray(value)
                  ? value.join("、")
                  : key === "estimated_minutes"
                    ? `${value} 分钟`
                    : key === "age"
                      ? `${value} 岁`
                      : asText(value)}
              </b>
            </div>
          ))}
      </div>
      <div className="graph-neighbors">
        <h4>直接关系 · {connections.length}</h4>
        {connections.slice(0, 16).map((edge) => {
          const otherId =
              edge.source === selected.id ? edge.target : edge.source,
            other = data.nodes.find((node) => node.id === otherId);
          return other ? (
            <button key={edge.id} onClick={() => setSelectedId(other.id)}>
              <span>{edge.label}</span>
              <b>{other.label}</b>
            </button>
          ) : null;
        })}
      </div>
    </aside>
  );
}

function KnowledgeGraphPanel({
  query,
  refreshKey,
  canManage,
  onDetail,
}: {
  query: string;
  refreshKey: number;
  canManage: boolean;
  onDetail: (recipeId: string) => void;
}) {
  const [status, setStatus] = useState<any>(),
    [data, setData] = useState<GraphPayload>(),
    [loading, setLoading] = useState(true),
    [syncing, setSyncing] = useState(false),
    [error, setError] = useState(""),
    [selectedId, setSelectedId] = useState(""),
    [relation, setRelation] = useState("ALL");
  const load = async () => {
    setLoading(true);
    setError("");
    try {
      const nextStatus = await api("/api/v1/knowledge-graph/status");
      setStatus(nextStatus);
      if (nextStatus.connected && Number(nextStatus.recipes) > 0) {
        const graph = (await api(
          `/api/v1/knowledge-graph?query=${encodeURIComponent(query)}&recipe_limit=12&edge_limit=88`,
        )) as GraphPayload;
        setData(graph);
        setSelectedId(
          graph.nodes.find((node) => node.type === "recipe")?.id || "",
        );
      } else setData(undefined);
    } catch (reason: any) {
      setError(reason.message);
    } finally {
      setLoading(false);
    }
  };
  useEffect(() => {
    void load();
  }, [refreshKey]);
  const sync = async () => {
    setSyncing(true);
    setError("");
    try {
      await api("/api/v1/admin/knowledge-graph/sync", { method: "POST" });
      await load();
    } catch (reason: any) {
      setError(reason.message);
    } finally {
      setSyncing(false);
    }
  };
  if (loading)
    return (
      <div className="graph-loading">
        <i className="loader" />
        <b>正在连接 Neo4j</b>
        <span>读取菜谱、食材、标签与烹饪方式关系…</span>
      </div>
    );
  if (!status?.connected || Number(status?.recipes) === 0)
    return (
      <div className="graph-setup glass">
        <div className="graph-setup-icon">
          <Network />
        </div>
        <span className="eyebrow">Neo4j 菜谱知识图谱</span>
        <h2>
          {status?.connected
            ? "图数据库已连接，等待同步"
            : "连接 Neo4j 后探索菜谱关系"}
        </h2>
        <p>
          {error || status?.message || (canManage
            ? "请在服务器完成图数据库连接配置。"
            : "知识图谱暂不可用，请联系系统管理员。")}
        </p>
        <div className="graph-setup-actions">
          {canManage && status?.connected && (
            <button className="graph-primary" onClick={sync} disabled={syncing}>
              {syncing ? <RefreshCw className="spinning" /> : <Database />}
              {syncing ? "正在同步 2000 道菜谱" : "同步全部菜谱到 Neo4j"}
            </button>
          )}
          <button className="graph-secondary" onClick={load}>
            <RefreshCw />
            重新检测连接
          </button>
        </div>
      </div>
    );
  if (!data || !data.nodes.length)
    return (
      <div className="graph-empty">
        <Search />
        <h2>没有找到相关关系</h2>
        <p>可以尝试搜索具体菜名，或输入“鸡蛋”“豆腐”等食材。</p>
      </div>
    );
  const filters = [
    { key: "ALL", label: "全部关系" },
    { key: "USES", label: "食材" },
    { key: "TAGGED_AS", label: "标签" },
    { key: "COOKED_BY", label: "烹饪方式" },
    { key: "FROM_SOURCE", label: "来源" },
    { key: "SUITABLE_FOR_MEAL", label: "适用餐次" },
    { key: "HAS_TASTE", label: "口味" },
    { key: "HAS_NUTRITION_ROLE", label: "营养角色" },
    { key: "SUITABLE_FOR_POPULATION", label: "适宜人群" },
  ];
  return (
    <>
      <div className="graph-status">
        <div>
          <i />
          <b>Neo4j 已连接</b>
          <span>{canManage
            ? `${Number(data.summary.recipes).toLocaleString()} 道菜谱 · ${Number(data.summary.nodes).toLocaleString()} 个节点 · ${Number(data.summary.relationships).toLocaleString()} 条关系`
            : "菜谱关系已就绪"}</span>
        </div>
        {canManage && <span>当前显示 {Number(data.summary.visible_nodes)} 个节点</span>}
      </div>
      <div className="graph-filter" role="group" aria-label="关系类型筛选">
        {filters.map((item) => (
          <button
            key={item.key}
            className={relation === item.key ? "active" : ""}
            aria-pressed={relation === item.key}
            onClick={() => setRelation(item.key)}
          >
            {item.label}
          </button>
        ))}
      </div>
      <div className="graph-workbench">
        <KnowledgeGraphCanvas
          data={data}
          relation={relation}
          selectedId={selectedId}
          setSelectedId={setSelectedId}
        />
        <GraphDetail
          data={data}
          selectedId={selectedId}
          setSelectedId={setSelectedId}
          onOpenRecipe={onDetail}
        />
      </div>
      <div className="graph-legend" aria-label="图谱节点图例">
        <span>
          <i className="recipe" />
          菜谱
        </span>
        <span>
          <i className="ingredient" />
          食材
        </span>
        <span>
          <i className="tag" />
          标签
        </span>
        <span>
          <i className="method" />
          烹饪方式
        </span>
        <span>
          <i className="source" />
          数据来源
        </span>
        <span>
          <i className="meal_type" />
          餐次
        </span>
        <span>
          <i className="nutrition_role" />
          营养角色
        </span>
        <small>滚轮缩放 · 拖动画布 · 拖动节点 · 点击查看详情</small>
      </div>
      <div className="graph-accessible-list">
        <h3>当前菜谱列表</h3>
        {data.nodes
          .filter((node) => node.type === "recipe")
          .map((node) => (
            <button key={node.id} onClick={() => setSelectedId(node.id)}>
              {node.label}
              <span>
                {data.edges.filter((edge) => edge.source === node.id).length}{" "}
                条关系
              </span>
            </button>
          ))}
      </div>
    </>
  );
}

function ProfileKnowledgeGraphPanel({
  query,
  refreshKey,
  canManage,
}: {
  query: string;
  refreshKey: number;
  canManage: boolean;
}) {
  const [status, setStatus] = useState<any>(),
    [data, setData] = useState<GraphPayload>(),
    [loading, setLoading] = useState(true),
    [syncing, setSyncing] = useState(false),
    [error, setError] = useState(""),
    [selectedId, setSelectedId] = useState(""),
    [relation, setRelation] = useState("ALL");
  const load = async () => {
    setLoading(true);
    setError("");
    try {
      const nextStatus = await api("/api/v1/knowledge-graph/status");
      setStatus(nextStatus);
      if (nextStatus.connected && Number(nextStatus.users) > 0) {
        const graph = (await api(
          `/api/v1/knowledge-graph/profiles?query=${encodeURIComponent(query)}&profile_limit=12&edge_limit=96`,
        )) as GraphPayload;
        setData(graph);
        setSelectedId(
          graph.nodes.find((node) => node.type === "profile")?.id || "",
        );
      } else setData(undefined);
    } catch (reason: any) {
      setError(reason.message);
    } finally {
      setLoading(false);
    }
  };
  useEffect(() => {
    void load();
  }, [refreshKey]);
  const sync = async () => {
    setSyncing(true);
    setError("");
    try {
      await api("/api/v1/admin/knowledge-graph/sync", { method: "POST" });
      await load();
    } catch (reason: any) {
      setError(reason.message);
    } finally {
      setSyncing(false);
    }
  };
  if (loading)
    return (
      <div className="graph-loading">
        <i className="loader" />
        <b>正在连接 Neo4j</b>
        <span>读取档案、健康状态、过敏食材、目标与体检指标关系…</span>
      </div>
    );
  if (!status?.connected || Number(status?.users) === 0)
    return (
      <div className="graph-setup glass">
        <div className="graph-setup-icon">
          <HeartPulse />
        </div>
        <span className="eyebrow">Neo4j 健康档案知识图谱</span>
        <h2>
          {status?.connected
            ? "图数据库已连接，等待同步用户档案"
            : "连接 Neo4j 后探索健康档案关系"}
        </h2>
        <p role={error ? "alert" : undefined}>
          {error || status?.message || (canManage
            ? "请在服务器完成图数据库连接配置。"
            : "知识图谱暂不可用，请联系系统管理员。")}
        </p>
        <div className="graph-setup-actions">
          {canManage && status?.connected && (
            <button className="graph-primary" onClick={sync} disabled={syncing}>
              {syncing ? <RefreshCw className="spinning" /> : <Database />}
              {syncing ? "正在同步菜谱与用户档案" : "同步 50 份档案到 Neo4j"}
            </button>
          )}
          <button className="graph-secondary" onClick={load}>
            <RefreshCw />
            重新检测连接
          </button>
        </div>
      </div>
    );
  if (!data || !data.nodes.length)
    return (
      <div className="graph-empty">
        <Search />
        <h2>没有找到相关档案关系</h2>
        <p>可以尝试搜索“用户 3”“高血压”“花生”“补气血”或“清淡”。</p>
      </div>
    );
  const filters = [
    { key: "ALL", label: "全部关系" },
    { key: "HAS_STATUS", label: "健康状态" },
    { key: "ALLERGIC_TO", label: "过敏食材" },
    { key: "HAS_GOAL", label: "健康目标" },
    { key: "PREFERS_TASTE", label: "口味偏好" },
    { key: "HAS_METRIC", label: "体检指标" },
    { key: "HAS_ATTRIBUTE", label: "档案属性" },
  ];
  return (
    <>
      <div className="graph-status profile-graph-status">
        <div>
          <i />
          <b>Neo4j 已连接</b>
          <span>
            {Number(data.summary.users).toLocaleString()} 份档案 ·{" "}
            {Number(data.summary.nodes).toLocaleString()} 个全局节点 ·{" "}
            {Number(data.summary.relationships).toLocaleString()} 条全局关系
          </span>
        </div>
        <span>
          当前显示 {Number(data.summary.visible_profiles)} 份档案 ·{" "}
          {Number(data.summary.visible_nodes)} 个节点
        </span>
      </div>
      <div
        className="graph-filter"
        role="group"
        aria-label="用户档案关系类型筛选"
      >
        {filters.map((item) => (
          <button
            key={item.key}
            className={relation === item.key ? "active" : ""}
            aria-pressed={relation === item.key}
            onClick={() => setRelation(item.key)}
          >
            {item.label}
          </button>
        ))}
      </div>
      <div className="graph-workbench profile-graph-workbench">
        <KnowledgeGraphCanvas
          data={data}
          relation={relation}
          selectedId={selectedId}
          setSelectedId={setSelectedId}
        />
        <GraphDetail
          data={data}
          selectedId={selectedId}
          setSelectedId={setSelectedId}
        />
      </div>
      <div className="graph-legend" aria-label="用户健康图谱节点图例">
        <span>
          <i className="profile" />
          用户档案
        </span>
        <span>
          <i className="health_status" />
          健康状态
        </span>
        <span>
          <i className="allergen" />
          过敏食材
        </span>
        <span>
          <i className="health_goal" />
          健康目标
        </span>
        <span>
          <i className="taste" />
          口味偏好
        </span>
        <span>
          <i className="metric" />
          体检指标
        </span>
        <small>形状与颜色共同区分类型 · 支持滚轮、拖动和键盘</small>
      </div>
      <div className="graph-accessible-list">
        <h3>当前档案关系列表</h3>
        {data.nodes
          .filter((node) => node.type === "profile")
          .map((node) => (
            <button key={node.id} onClick={() => setSelectedId(node.id)}>
              {node.label}
              <span>
                {data.edges.filter((edge) => edge.source === node.id).length}{" "}
                条关系
              </span>
            </button>
          ))}
      </div>
    </>
  );
}

function RecipeLibrary(p: any) {
  const openInGraph = sessionStorage.getItem("fotile-open-recipe-graph") === "1";
  const total = Number(p.total) || 0,
    pages = Math.ceil(total / PAGE_SIZE),
    [mode, setMode] = useState<"list" | "graph">(openInGraph ? "graph" : "list"),
    [graphRefresh, setGraphRefresh] = useState(openInGraph ? 1 : 0);
  useEffect(() => { sessionStorage.removeItem("fotile-open-recipe-graph"); }, []);
  const search = () =>
    mode === "list" ? p.search() : setGraphRefresh((value) => value + 1);
  return (
    <>
      <ViewHead
        title="真实菜谱知识库"
        description="浏览完整菜谱，或切换到关系图谱探索菜品、食材和烹饪方式。"
        badge={mode === "list" ? "全部原始菜谱完整保留" : "菜谱关系图谱"}
      />
      <div
        className="library-mode"
        role="group"
        aria-label="菜谱知识库显示模式"
      >
        <button
          className={mode === "list" ? "active" : ""}
          aria-pressed={mode === "list"}
          onClick={() => setMode("list")}
        >
          <List />
          菜谱列表
        </button>
        <button
          className={mode === "graph" ? "active" : ""}
          aria-pressed={mode === "graph"}
          onClick={() => {
            setMode("graph");
            setGraphRefresh((value) => value + 1);
          }}
        >
          <Network />
          知识图谱
        </button>
      </div>
      <div className="toolbar">
        <div className="searchbox">
          <Search />
          <input
            value={asText(p.query)}
            onChange={(e) => p.setQuery(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && search()}
            placeholder={
              mode === "list"
                ? "搜索菜名、食材或标签"
                : "输入菜名或食材，探索关联网络"
            }
          />
        </div>
        <button className="filter-btn" onClick={search}>
          <Search />
          {mode === "list" ? "搜索" : "探索图谱"}
        </button>
        <span className="total-count">共 {total.toLocaleString()} 道</span>
      </div>
      {mode === "list" ? (
        <>
          {p.loading ? (
            <div className="catalog-loading">
              <i className="loader" />
              <span>正在查找菜谱…</span>
            </div>
          ) : (
            <div className="recipe-grid">
              {asList(p.recipes).map((r: any, i: number) => (
                <article
                  className="library-card glass"
                  key={asText(r?.recipe_id, String(i))}
                  style={
                    {
                      "--delay": `${i * 35}ms`,
                      "--tone": [`#164d40`, `#6a4228`, `#305b3c`, `#4f695d`][
                        i % 4
                      ],
                    } as React.CSSProperties
                  }
                >
                  <div className="dish-visual recipe-photo">
                    <img
                      src={
                        r.image?.url ||
                        "/assets/images/recipes/recipe-placeholder.svg"
                      }
                      alt={`${asText(r?.name)} 菜品图片`}
                      width="362"
                      height="362"
                      loading="lazy"
                    />
                    <em>{Number(r?.estimated_minutes) || 0} 分钟</em>
                  </div>
                  <div className="library-body">
                    <h2>{asText(r?.name, "未命名菜品")}</h2>
                    <p>{asText(r.description) || joinText(r?.ingredients)}</p>
                    <div className="library-readiness">
                      <i
                        style={{
                          width: `${Math.round(Number(r.ingredient_readiness?.completion_ratio || 0) * 100)}%`,
                        }}
                      />
                      <span>
                        {r.ingredient_readiness?.summary ||
                          "登录后查看食材准备情况"}
                      </span>
                    </div>
                    <footer>
                      <span>
                        来源行{" "}
                        {r?.provenance?.source_row ??
                          r.source?.source_row ??
                          "—"}
                      </span>
                      <button onClick={() => p.onDetail?.(r.recipe_id)}>
                        查看详情
                      </button>
                    </footer>
                  </div>
                </article>
              ))}
            </div>
          )}
          <div className="pagination">
            <button
              disabled={p.page <= 1}
              onClick={() => p.setPage(p.page - 1)}
              aria-label="上一页"
            >
              <ChevronLeft />
            </button>
            <span>
              第 <b>{p.page}</b> / {pages || 1} 页
            </span>
            <button
              disabled={p.page >= pages}
              onClick={() => p.setPage(p.page + 1)}
              aria-label="下一页"
            >
              <ChevronRight />
            </button>
          </div>
        </>
      ) : (
        <KnowledgeGraphPanel
          query={asText(p.query)}
          refreshKey={graphRefresh}
          canManage={Boolean(p.canManage)}
          onDetail={p.onDetail}
        />
      )}
    </>
  );
}
function radarPoints(values: (number | null)[]) {
  return values
    .map((value, index) => {
      const angle = -Math.PI / 2 + (index * Math.PI) / 3,
        radius = (90 * (value ?? 0)) / 100;
      return `${(Math.cos(angle) * radius).toFixed(1)},${(Math.sin(angle) * radius).toFixed(1)}`;
    })
    .join(" ");
}
function Evaluation({ data }: any) {
  if (!data)
    return (
      <div className="catalog-loading">
        <i className="loader" />
        <span>正在读取最新评测报告…</span>
      </div>
    );
  const safety = toPercent(data.safety?.hard_constraint_satisfaction_rate),
    auth = toPercent(data.recipe_authenticity_rate),
    coverage = toPercent(data.multi_user?.user_coverage),
    conflict = toPercent(data.conversation?.conflict_detection_rate);
  const dialogue = [
    toPercent(data.conversation?.constraint_retention_rate),
    toPercent(data.conversation?.context_consistency),
    toPercent(data.conversation?.minimal_change_score),
  ].filter((x): x is number => x !== null);
  const dialogueScore = dialogue.length
      ? dialogue.reduce((sum, value) => sum + value, 0) / dialogue.length
      : null,
    completeness = dataCompleteness(data);
  const nutrition = toPercent(
    data.nutrition?.average_structure_score ??
      data.nutrition?.balanced_menu_rate,
  );
  const externalMeasured = data.performance_ms?.external_llm?.measured === true;
  const performance = toPercent(
    data.performance_ms?.radar_score ?? data.performance_ms?.application_score,
  );
  const score = observedScore(data),
    missing =
      Number(data.data_quality?.missing_ingredients || 0) +
      Number(data.data_quality?.missing_steps || 0) +
      Number(data.data_quality?.missing_label || 0);
  const allergenCount = Number(data.safety?.allergen_violation_count || 0),
    tabooCount = Number(data.safety?.taboo_violation_count || 0),
    exceptionCount = Number(data.safety?.exceptions || 0);
  const conflictMetrics = data.conversation?.conflict_detection || {},
    statusTitle =
      score === null
        ? "等待可用评测数据"
        : score >= 90
          ? "已测项目整体表现良好"
          : score >= 70
            ? "已测项目存在可优化项"
            : "已测项目需要重点改进";
  const reportBadge = data.generated_at
    ? `报告 ${new Date(data.generated_at).toLocaleString("zh-CN")}`
    : "已读取最新报告";
  const multiScore =
    coverage === null
      ? null
      : (coverage + (toPercent(data.multi_user?.taste_diversity) ?? coverage)) /
        2;
  const radarValues = [
    safety,
    auth,
    multiScore,
    nutrition,
    dialogueScore,
    performance,
  ];
  const radarLabels = [
    "安全",
    "真实性",
    "多人",
    "营养结构",
    "对话",
    "本地性能",
  ];
  const radarSummary = radarLabels
    .map(
      (label, index) =>
        `${label} ${radarValues[index] === null ? "未测" : `${radarValues[index]!.toFixed(1)}%`}`,
    )
    .join("，");
  return (
    <>
      <ViewHead
        title="可信评测中心"
        description="全部数值直接来自最近一次评测报告；没有实际测量的数据明确显示为未测。"
        badge={reportBadge}
      />
      <article className="eval-hero glass">
        <div>
          <h2>{statusTitle}</h2>
          <p>
            该分数是当前已测指标的算术均值，不是预设分数，也不等同于组委会最终得分。营养只评价可审计的餐盘结构，不伪造营养素数值。
          </p>
        </div>
        <div>
          <strong>{score ?? "—"}</strong>
          <span>
            / 100
            <br />
            已测指标均值
          </span>
        </div>
      </article>
      <div className="eval-grid">
        <article className="metric-panel glass">
          <div className="panel-head">
            <div>
              <h2>核心评测指标</h2>
              <small>真实值、低分项和未测项同时展示</small>
            </div>
          </div>
          <Metric label="硬约束满足率" value={safety} />
          <Metric label="菜谱真实性" value={auth} />
          <Metric
            label="正式对话通过率"
            value={toPercent(data.competition?.official_dialog_pass_rate)}
          />
          <Metric
            label="扩展变体通过率"
            value={toPercent(data.competition?.extended_dialog_pass_rate)}
          />
          <Metric label="冲突检测准确率" value={conflict} />
          <Metric label="用户覆盖率" value={coverage} />
          <Metric label="营养结构得分" value={nutrition} />
          <Metric label="性能综合得分" value={performance} />
          <Metric label="数据字段完整度" value={completeness} />
        </article>
        <article className="metric-panel glass">
          <div className="panel-head">
            <div>
              <h2>数据质量实况</h2>
              <small>缺失、重复与有效记录均如实保留</small>
            </div>
          </div>
          <div className="eval-stats">
            <Stat
              label="菜谱总量"
              value={data.data_quality?.total_recipes ?? "—"}
              detail={`字段缺失 ${missing} 项`}
              icon={<BookOpen />}
            />
            <Stat
              label="正式对话"
              value={data.data_quality?.dialog_cases ?? "—"}
              detail={`${data.competition?.official_turns ?? "—"} 个交互轮次`}
              icon={<MessageSquare />}
            />
            <Stat
              label="营养结构菜单"
              value={data.nutrition?.menus_evaluated ?? "—"}
              detail={`均衡率 ${nutrition === null ? "未测" : `${(toPercent(data.nutrition?.balanced_menu_rate) ?? 0).toFixed(1)}%`}`}
              icon={<Utensils />}
            />
            <Stat
              label="伪造营养数值"
              value={data.nutrition?.fabricated_numeric_values ?? "—"}
              detail="定量营养素仍明确标注未测"
              icon={<ShieldCheck />}
            />
          </div>
        </article>
        <article className="metric-panel glass">
          <div className="panel-head">
            <div>
              <h2>安全与测量状态</h2>
              <small>本地性能与外部模型网络性能分开报告</small>
            </div>
          </div>
          <div className="audit-list">
            <Audit
              title="冲突真值集"
              detail={`${conflictMetrics.cases ?? 0} 组：${conflictMetrics.positive_cases ?? 0} 组冲突 / ${conflictMetrics.negative_cases ?? 0} 组非冲突；精确率 ${toPercent(conflictMetrics.precision)?.toFixed(1) ?? "未测"}%，召回率 ${toPercent(conflictMetrics.recall)?.toFixed(1) ?? "未测"}%`}
              status={conflict === null ? "未测" : "已测"}
            />
            <Audit
              title="营养结构评测"
              detail={`${data.nutrition?.menus_evaluated ?? 0} 套菜单；主食、蛋白质来源和蔬菜三类覆盖得分 ${nutrition?.toFixed(1) ?? "未测"}%`}
              status={nutrition === null ? "未测" : "已测"}
            />
            <Audit
              title="本地应用性能"
              detail={`${data.performance_ms?.sample_count ?? 0} 次实测；单轮 p95 ${Number(data.performance_ms?.application?.p95 || 0).toFixed(1)} ms，多轮均值 ${Number(data.performance_ms?.multi_turn_average || 0).toFixed(1)} ms`}
              status={data.performance_ms?.measured ? "已测" : "未测"}
            />
            <Audit
              title="过敏原与忌口"
              detail={`${allergenCount + tabooCount} 项违规 · ${data.data_quality?.users ?? 0} 份档案参与扫描`}
              status={allergenCount + tabooCount === 0 ? "通过" : "发现问题"}
            />
            <Audit
              title="评测运行异常"
              detail={`${exceptionCount} 项异常`}
              status={exceptionCount === 0 ? "通过" : "发现问题"}
            />
            <Audit
              title="外部大模型性能"
              detail={
                externalMeasured
                  ? `真实 Qwen ${asText(data.performance_ms?.external_llm?.model, "模型")}：首 Token p95 ${Number(data.performance_ms?.external_llm?.ttft_ms?.p95 || 0).toFixed(1)} ms，端到端 p95 ${Number(data.performance_ms?.external_llm?.end_to_end_ms?.p95 || 0).toFixed(1)} ms`
                  : asText(
                      data.performance_ms?.external_llm?.reason,
                      "真实 API 性能未测",
                    )
              }
              status={externalMeasured ? "已测" : "未测"}
            />
          </div>
        </article>
        <article className="metric-panel glass radar-panel">
          <div className="panel-head">
            <div>
              <h2>能力雷达</h2>
              <small>图形与下方精确值来自同一份评测报告</small>
            </div>
          </div>
          <svg
            viewBox="0 0 260 240"
            className="radar"
            aria-label={`系统能力雷达图：${radarSummary}`}
          >
            <g transform="translate(130 118)">
              <polygon points="0,-90 78,-45 78,45 0,90 -78,45 -78,-45" />
              <polygon points="0,-60 52,-30 52,30 0,60 -52,30 -52,-30" />
              <path d="M0-90V90M-78-45 78 45M78-45-78 45" />
              <polygon
                className="radar-shape"
                points={radarPoints(radarValues)}
              />
              <text x="0" y="-103" textAnchor="middle">
                安全
              </text>
              <text x="88" y="-47">
                真实性
              </text>
              <text x="88" y="52">
                多人
              </text>
              <text x="0" y="108" textAnchor="middle">
                营养
              </text>
              <text x="-112" y="52">
                对话
              </text>
              <text x="-110" y="-47">
                性能
              </text>
            </g>
          </svg>
          <div className="radar-values">
            {radarLabels.map((label, index) => (
              <span key={label}>
                <b>{label}</b>
                {radarValues[index] === null
                  ? "未测"
                  : `${radarValues[index]!.toFixed(1)}%`}
              </span>
            ))}
          </div>
          <div className="radar-note">
            {externalMeasured
              ? "性能得分采用真实 Qwen 流式首 Token 与端到端实测。"
              : "外部模型未测时，性能得分退回本地应用链路，并明确标注来源。"}
          </div>
        </article>
      </div>
    </>
  );
}
function Metric({ label, value }: { label: string; value: number | null }) {
  const shown = value === null ? "未测" : `${value.toFixed(1)}%`;
  return (
    <div className={`metric-row ${value === null ? "unmeasured" : ""}`}>
      <span>{label}</span>
      <div>
        <i style={{ width: value === null ? "0%" : `${value}%` }} />
      </div>
      <b>{shown}</b>
    </div>
  );
}
function Audit({
  title,
  detail,
  status,
}: {
  title: string;
  detail: string;
  status: "通过" | "发现问题" | "已测" | "未测";
}) {
  return (
    <div
      className={`audit ${status === "发现问题" ? "warning" : status === "未测" ? "unmeasured" : ""}`}
    >
      <i>
        <Check />
      </i>
      <div>
        <b>{title}</b>
        <p>{detail}</p>
      </div>
      <time>{status}</time>
    </div>
  );
}

createRoot(document.getElementById("root")!).render(<App />);
