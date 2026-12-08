import "./polyfills";
import React, { Suspense, lazy, useEffect, useRef, useState } from "react";
import {
  BarChart3,
  Bell,
  BookOpen,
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
  LayoutGrid,
  List,
  LogOut,
  MessageSquare,
  MessageSquarePlus,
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
import {
  AdminDashboardPage,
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
  PlanDetailPage,
  RecipeDetailModal,
  SavedPlansPage,
  ShoppingPage,
  UserHome,
} from "./components/ProductPages";
import {
  Account,
  API_BASE,
  api,
  getSession,
  planningTurn,
  logout,
  Session,
} from "./services/api";
import "./style.css";
import "./reporting.css";
import "./user-spaces.css";
import "./workspace.css";
import "./evaluation.css";
import "./scheme-a.css";
import { createId } from "./utils/id";
import { useSchemeAMotion } from "./utils/schemeAMotion";
import { DishRequirements } from "./components/DishRequirements";
import { MealIntake } from "./components/MealIntake";
import { ModelSourceSwitch } from "./components/ModelSourceSwitch";

const HealthOverviewPage = lazy(() => import("./reporting/HealthOverviewPage").then((module) => ({ default: module.HealthOverviewPage })));
const NutritionReportPage = lazy(() => import("./reporting/ReportWorkspace").then((module) => ({ default: module.NutritionReportPage })));

const RECIPE_PAGE_SIZE = 20;
type Tab =
  | "首页"
  | "登录"
  | "我的首页"
  | "健康概览"
  | "智能总览"
  | "单人规划"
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
  | "菜谱管理"
  | "系统日志"
  | "场景设置"
  | "评测中心";

/** 只改界面显示名，内部 Tab 键与路由保持不变，避免影响历史会话与深链。 */
const TAB_LABELS: Partial<Record<Tab, string>> = {
  "单人规划": "一餐规划",
  "菜谱库": "菜谱知识库",
};

const labelOf = (name: string): string => (TAB_LABELS as Record<string, string>)[name] || name;

/** 单人规划页固定的四条快捷输入（可按需改动，顺序即展示顺序）。 */
const SINGLE_PLANNER_PROMPTS = [
  "今天想吃得清淡一点。",
  "周末想请几个人来家里吃饭，你帮我设计一桌菜。",
  "大概六个人，稍微正式点，但别整得太难做。",
  "退回上一版。",
];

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
    toPercent(data.household?.user_coverage),
    toPercent(data.household?.taste_diversity),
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

const spaces = [
  { root:"膳食计划", tabs:[{name:"膳食计划",label:"生成计划",path:"plans/new"},{name:"我的方案",label:"我的方案",path:"plans/saved"}] },
  { root:"家庭食材", tabs:[{name:"家庭食材",label:"冰箱库存",path:"pantry/stock"},{name:"购物清单",label:"购物清单",path:"pantry/shopping"}] },
  { root:"菜谱库", tabs:[{name:"菜谱库",label:"菜谱知识库",path:"recipes/all"},{name:"我的收藏",label:"我的收藏",path:"recipes/favorites"}] },
] as const;
const userRoutes = [
  ...spaces.flatMap(space => [...space.tabs] as {name:Tab;label:string;path:string}[]),
  {name:"营养报告" as Tab, path:"reports/nutrition"}, {name:"家庭健康" as Tab, path:"family/health"}, {name:"我的厨房" as Tab, path:"kitchen/equipment"},
  {name:"我的首页",path:"home/overview"}, {name:"健康概览",path:"health/overview"},
  {name:"单人规划",path:"plans/personal"}, {name:"个人档案",path:"account/profile"},
] satisfies {name: Tab; path: string}[];
const adminRoutes: {name: Tab; path: string}[] = [
  {name:"仪表盘",path:"admin/dashboard"}, {name:"健康规则",path:"admin/rules"},
  {name:"场景设置",path:"admin/scenarios"}, {name:"用户管理",path:"admin/users"},
  {name:"菜谱管理",path:"admin/recipes"},
  {name:"菜谱库",path:"admin/library"},
  {name:"系统日志",path:"admin/logs"},
  {name:"评测中心",path:"admin/evaluation"},
];
function readSpace(role?: Account["role"]): {tab:Tab; id:string} | null {
  const [section,view,id="",...extra]=window.location.hash.slice(1).split("/");
  const routes=role==="ADMIN" ? adminRoutes : role==="USER" ? userRoutes : [...userRoutes,...adminRoutes];
  const route=routes.find(item=>item.path===section+"/"+view);
  if(!route || extra.length || (id && !["我的方案","购物清单"].includes(route.name)) || !/^[\w-]*$/.test(id))return null;
  return {tab:route.name,id};
}

function App() {
  const [tab, setTab] = useState<Tab>(()=>{
    const user=getSession()?.user;
    if (new URLSearchParams(location.search).get("view") === "dashboard")
      return user ? (user.role === "ADMIN" ? "仪表盘" : "我的首页") : "登录";
    return user ? readSpace(user.role)?.tab || "首页" : readSpace() ? "登录" : "首页";
  }),
    [entryId,setEntryId]=useState(()=>readSpace()?.id || ""),
    [favoriteRevision,setFavoriteRevision]=useState(0),
    [users, setUsers] = useState<User[]>([]),
    [stats, setStats] = useState<any>({});
  const [session, setSession] = useState<Session | null>(getSession),
    account: Account | null = session?.user ?? null;
  const [singleOut, setSingleOut] = useState<any>();
  const [singleQuery, setSingleQuery] = useState("今晚想吃清淡一点的家常饭");
  // 话术详略：默认简洁（快、好读）；localStorage 记住选择
  const [briefMode, setBriefMode] = useState(() => localStorage.getItem("diet-brief") !== "0");
  // 轻量处理步骤：等待时一行行滚动，出结果后折叠
  const [streamSteps, setStreamSteps] = useState<string[]>([]);
  const [stepsOpen, setStepsOpen] = useState(false);
  // 菜单先于正文出现：meta 事件到达时就把菜品铺出来
  const [streamMenu, setStreamMenu] = useState<any[] | null>(null);
  useEffect(() => { localStorage.setItem("diet-brief", briefMode ? "1" : "0"); }, [briefMode]);
  const [singleSelected, setSingleSelected] = useState<string[]>([]);
  const [loading, setLoading] = useState(""),
    [error, setError] = useState(""),
    [toast, setToast] = useState("");
  const [recipes, setRecipes] = useState<any[]>([]),
    [recipeTotal, setRecipeTotal] = useState(0),
    [recipeQuery, setRecipeQuery] = useState(""),
    [listing, setListing] = useState({query:"", page:1}),
    [recipeLoading,setRecipeLoading] = useState(false),
    [recipeError,setRecipeError] = useState(""),
    [graphTarget,setGraphTarget] = useState<{query:string} | null>(null);
  const [evaluation, setEvaluation] = useState<any>();
  const [evaluationError, setEvaluationError] = useState("");
  const [evaluationRevision, setEvaluationRevision] = useState(0);
  const [singleMessages, setSingleMessages] = useState<Message[]>([]);
  const [profileError,setProfileError]=useState(""), [profileRevision,setProfileRevision]=useState(0);
  const [detailRecipeId, setDetailRecipeId] = useState("");
  const singleChat = useRef<{id: string; request?: AbortController}>({id: ""});

  function resetSingleConversation(draft = "") {
    singleChat.current.request?.abort();
    singleChat.current = { id: createId() };
    setSingleMessages([]);
    setSingleOut(undefined);
    setStreamMenu(null);      // 流式菜单也要清，否则右边还挂着上一轮的菜
    setStreamSteps([]);
    setStepsOpen(false);
    setSingleQuery(draft);
    setLoading("");
    setError("");
    setToast("");
  }

  useEffect(()=>{
    document.title=tab==="首页" ? "方太膳食智研" : `${labelOf(tab)} · 方太膳食智研`;
  },[tab]);
  useSchemeAMotion(`${account ? account.role : "guest"}:${tab}`);
  useEffect(()=>{
    const loginAgain=()=>{
      setSession(null); setTab("登录"); setDetailRecipeId(""); setGraphTarget(null); setToast("");
    };
    window.addEventListener("dietary-session-expired",loginAgain);
    return ()=>window.removeEventListener("dietary-session-expired",loginAgain);
  },[]);
  useEffect(() => {
    const url = new URL(location.href);
    if (url.searchParams.get("view") !== "dashboard") return;
    url.searchParams.delete("view");
    const user = getSession()?.user;
    url.hash = user?.role === "ADMIN" ? "admin/dashboard" : "home/overview";
    history.replaceState(history.state, "", url);
  }, []);
  useEffect(() => {
    api("/health")
      .then(setStats)
      .catch((e) => setError(e.message));
  }, []);
  useEffect(() => {
    if (!account) {
      setUsers([]);
      setSingleSelected([]);
      setProfileError("");
      resetSingleConversation("今晚想吃清淡一点的家常饭");
      setRecipes([]); setRecipeTotal(0); setRecipeQuery(""); setListing({query:"",page:1});
      return;
    }
    const controller=new AbortController();
    setProfileError("");
    if(account.role !== "USER") { setUsers([]); setSingleSelected([]); return; }
    api("/api/v1/me/profile", {signal:controller.signal})
      .then((data) => {
        if(controller.signal.aborted) return;
        const list = Array.isArray(data) ? data : [data];
        setUsers(list);
        if (list.length) setSingleSelected([String(list[0].id)]);
      })
      .catch((e) => {
        if(controller.signal.aborted) return;
        setProfileError(e.message);
      });
    return ()=>controller.abort();
  }, [account?.id, account?.role, profileRevision]);
  useEffect(() => {
    if (tab !== "评测中心" || account?.role !== "ADMIN") return;
    const controller = new AbortController();
    setEvaluation(undefined);
    setEvaluationError("");
    api("/api/v1/evaluation/latest", { signal: controller.signal })
      .then((report) => {
        if (!controller.signal.aborted) setEvaluation(report);
      })
      .catch((e) => {
        if (!controller.signal.aborted) setEvaluationError(e.message || "请求失败，请稍后重试。");
      });
    return () => controller.abort();
  }, [tab, account?.id, account?.role, evaluationRevision]);
  useEffect(() => {
    if (tab !== "菜谱库" || !account) return;
    const controller = new AbortController();
    setRecipeLoading(true);
    setRecipeError("");
    const params = new URLSearchParams({
      q: listing.query, offset: String((listing.page - 1) * RECIPE_PAGE_SIZE), limit: String(RECIPE_PAGE_SIZE),
    });
    api(`/api/v1/recipes?${params}`, { signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) { setRecipes(data.items); setRecipeTotal(data.total); } })
      .catch(reason => { if (!controller.signal.aborted) setRecipeError(reason.message); })
      .finally(() => { if (!controller.signal.aborted) setRecipeLoading(false); });
    return () => controller.abort();
  }, [tab, listing, account?.id]);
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

  async function runSingle(override?: string, removeConstraintId?: string) {
    const sent = (typeof override === "string" ? override : singleQuery).trim();
    const requestSession = getSession()?.access_token;
    const chat = singleChat.current;
    if (!sent || !singleSelected[0] || !requestSession || chat.request) return;
    if (!chat.id) chat.id = createId();
    const controller = new AbortController();
    chat.request = controller;
    const isCurrent = () => singleChat.current === chat && getSession()?.access_token === requestSession;
    const clientMessageId = createId();
    setSingleMessages((old) => [...old, { role: "user", text: sent }]);
    setSingleQuery("");
    setLoading("single");
    setError("");
    try {
      const payload = {
        user_id: singleSelected[0],
        use_account_model: true,
        query: sent,
        dish_count: 4,
        client_message_id: clientMessageId,
        remove_constraint_id: removeConstraintId,
        brief: briefMode,
      };
      // 流式：先占位一条 AI 消息，逐 token 追加，done 时用完整响应刷新菜单
      let streamed = "";
      setStreamSteps([]);
      setStepsOpen(true);        // 思考阶段：步骤默认展开
      setStreamMenu(null);
      let bubbleOpened = false;   // 首个 token 到了才建气泡，避免空气泡与"正在输入"叠在一起
      let pendingMenu: any[] | null = null;   // 菜单先暂存，和首字一起渲染
      const patchLast = (text: string) =>
        setSingleMessages((old) => {
          if (!bubbleOpened) {
            bubbleOpened = true;
            return [...old, { role: "assistant", text }];
          }
          const next = [...old];
          for (let i = next.length - 1; i >= 0; i -= 1) {
            if (next[i].role === "assistant") { next[i] = { ...next[i], text }; break; }
          }
          return next;
        });
      let streamedOk = false;
      try {
        const resp = await fetch(API_BASE + `/v1/conversations/${chat.id}/turns/stream`, {
          method: "POST",
          signal: controller.signal,
          headers: {
            "Content-Type": "application/json",
            Authorization: `Bearer ${requestSession}`,
          },
          body: JSON.stringify(payload),
        });
        if (!resp.ok || !resp.body) throw new Error(`流式接口 ${resp.status}`);
        const reader = resp.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        let finalResponse: any = null;
        for (;;) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          let idx = buffer.indexOf("\n\n");
          while (idx >= 0) {
            const chunk = buffer.slice(0, idx);
            buffer = buffer.slice(idx + 2);
            idx = buffer.indexOf("\n\n");
            const evLine = chunk.split("\n").find((l) => l.startsWith("event: "));
            const dataLine = chunk.split("\n").find((l) => l.startsWith("data: "));
            if (!evLine || !dataLine) continue;
            const ev = evLine.slice(7).trim();
            let data: any = null;
            try { data = JSON.parse(dataLine.slice(6)); } catch { continue; }
            if (ev === "step") {
              const label = String(data.label || "");
              if (label) setStreamSteps((old) => [...old, label]);
            } else if (ev === "meta") {
              // 先只暂存，不渲染：等第一个字出来时，菜单和正文同帧出现
              if (Array.isArray(data.menu) && data.menu.length) pendingMenu = data.menu;
            } else if (ev === "delta") {
              if (!streamed && !bubbleOpened) {
                setStepsOpen(false);                 // 正文开始 → 收起思考
                if (pendingMenu) setStreamMenu(pendingMenu);   // 菜品与首字同时出现
              }
              streamed += data.t || "";
              patchLast(streamed);
            } else if (ev === "done") {
              finalResponse = data.response;
            }
          }
        }
        if (!isCurrent()) return;
        if (finalResponse) {
          setSingleOut(finalResponse);
          const finalText = asText(finalResponse.assistant_message, streamed || "菜单已更新。");
          patchLast(finalText);
        }
        streamedOk = true;
      } catch (streamErr) {
        if (streamedOk) throw streamErr;
        // 流式失败：回退一次性接口
        const result = await planningTurn(
          `/v1/conversations/${chat.id}/turns`,
          {
            method: "POST",
            signal: controller.signal,
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
          },
        );
        if (!isCurrent()) return;
        setSingleOut(result);
        setSingleMessages((old) => [
          ...old,
          { role: "assistant", text: asText(result.assistant_message, "菜单已更新。") },
        ]);
      }
      setToast("单人需求已应用到当前菜单");
    } catch (e: any) {
      if (!isCurrent()) return;
      setError(e.message);
      setSingleMessages((old) => [
        ...old,
        { role: "assistant", text: `本轮未修改菜单：${e.message}` },
      ]);
    } finally {
      if (isCurrent()) {
        chat.request = undefined;
        setLoading("");
      }
    }
  }
  useEffect(()=>{
    const restore=()=>{
      const route=readSpace(account?.role);
      const previous=history.state;
      setTab(route ? (account ? route.tab : "登录") : (account && previous?.account===account.id ? previous.tab : "首页"));
      setEntryId(route?.id || "");setDetailRecipeId("");setGraphTarget(null);setError("");
    };
    window.addEventListener("popstate",restore);window.addEventListener("hashchange",restore);
    return ()=>{window.removeEventListener("popstate",restore);window.removeEventListener("hashchange",restore);};
  },[account?.id,account?.role]);
  const go = (next: Tab, id="") => {
    const user=getSession()?.user;
    const route=(user?.role==="ADMIN" ? adminRoutes : userRoutes).find(item=>item.name===next);
    const hash=route ? "#"+route.path+(id ? "/"+encodeURIComponent(id) : "") : "";
    if(location.hash!==hash || tab!==next)history.pushState({account:user?.id,tab:next},"",location.pathname+location.search+hash);
    setEntryId(id);setTab(next);
    if(next!=="菜谱库") setGraphTarget(null);
    setError("");
    window.scrollTo({ top: 0, behavior: "instant" });
  };
  const enter = () =>
    account
      ? go(account.role === "ADMIN" ? "仪表盘" : "我的首页")
      : go("登录");
  const signedIn = (value: Session) => {
    setSession(value);
    const route=readSpace(value.user.role);
    go(route?.tab || (value.user.role === "ADMIN" ? "仪表盘" : "我的首页"),route?.id);
  };
  const signOut = async () => {
    try { await logout(); } catch { /* logout always clears the local session */ }
    setSession(null);
    setUsers([]);
    go("首页");
  };
  const userNav = [
    { name: "我的首页" as Tab, icon: Home },
    { name: "健康概览" as Tab, icon: BarChart3 },
    { name: "单人规划" as Tab, icon: UserRound },
    { name: "家庭健康" as Tab, icon: HeartPulse },
    { name: "家庭食材" as Tab, icon: Refrigerator },
    { name: "我的厨房" as Tab, icon: Utensils },
    { name: "膳食计划" as Tab, icon: CalendarDays },
    { name: "菜谱库" as Tab, icon: BookOpen },
    { name: "个人档案" as Tab, icon: HeartPulse },
    { name: "营养报告" as Tab, icon: FileText },
  ];
  const adminNav = [
    { name: "仪表盘" as Tab, icon: LayoutDashboard },
    { name: "健康规则" as Tab, icon: ShieldCheck },
    { name: "场景设置" as Tab, icon: SlidersHorizontal },
    { name: "用户管理" as Tab, icon: Users },
    { name: "菜谱管理" as Tab, icon: BookOpen },
    { name: "菜谱库" as Tab, icon: Database },
    { name: "系统日志" as Tab, icon: List },
    { name: "评测中心" as Tab, icon: BarChart3 },
  ];
  const nav = account?.role === "ADMIN" ? adminNav : userNav;
  const space=account?.role==="USER" ? spaces.find(group=>group.tabs.some(item=>item.name===tab)) : undefined;
  const navTab=space?.root || tab;
  const openPlan=(id:string)=>go("我的方案",id);
  if (tab === "首页") return <Landing enter={enter} />;
  if (tab === "登录" || !account)
    return <LoginScreen onLogin={signedIn} onBack={() => go("首页")} />;
  return (
    <div className={account.role === "USER" ? "app user-workspace" : "app admin-workspace"}>
      <a className="skip" href="#content" onClick={event=>{
        event.preventDefault(); document.getElementById("content")?.focus();
      }}>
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
        <WorkspaceNavigation items={nav} active={navTab} go={go}/>
        <div className="workspace-account">
            <span className="workspace-account-avatar" aria-hidden="true">
              {account.username.slice(0, 1).toUpperCase()}
            </span>
            <div className="workspace-account-identity">
              <b title={account.username}>{account.username}</b>
              <small>{account.role === "ADMIN" ? "管理员账号" : "普通用户账号"}</small>
            </div>
          <button type="button" onClick={signOut} title="退出登录" aria-label="退出登录">
            <LogOut aria-hidden="true" />
          </button>
        </div>
      </aside>
      <div className="shell">
        <header className="topbar">
          <div className="breadcrumb">
            <span>方太膳食智研</span>
            <i>/</i>
            <b>{labelOf(tab)}</b>
          </div>
          <TopActions go={go} account={account} signOut={signOut} onModelChange={() => {
            resetSingleConversation();
            window.dispatchEvent(new Event("dietary-model-changed"));
          }} />
        </header>
        <main className="workspace" id="content" tabIndex={-1}>
          {error && (
            <div className="error-banner" role="alert">
              <ShieldCheck />
              <span>{error}</span>
              <button onClick={() => setError("")}>关闭</button>
            </div>
          )}
          <PageErrorBoundary key={tab}>
            <div className="view active">
              {space && <nav className="space-tabs" aria-label="页内导航">{space.tabs.map(item=><button key={item.name}
                aria-current={tab===item.name?"page":undefined} className={tab===item.name?"active":""} onClick={()=>go(item.name)}>{item.label}</button>)}</nav>}
              {tab === "我的首页" && (
                <UserHome openPlan={openPlan} account={account} go={(page) => go(page as Tab)} />
              )}
              {tab === "健康概览" && <Suspense fallback={<div className="report-loading">正在加载健康概览…</div>}><HealthOverviewPage go={(page) => go(page as Tab)} /></Suspense>}
              {tab === "智能总览" && (
                <Dashboard stats={stats} evaluation={evaluation} go={go} />
              )}
              {tab === "单人规划" && (
                <SinglePlanner
                  users={users}
                  profileError={profileError}
                  retryProfile={()=>setProfileRevision(value=>value+1)}
                  onNewChat={() => resetSingleConversation()}
                  query={singleQuery}
                  setQuery={setSingleQuery}
                  run={runSingle}
                  brief={briefMode}
                  onToggleBrief={setBriefMode}
                  steps={streamSteps}
                  stepsOpen={stepsOpen}
                  onToggleSteps={setStepsOpen}
                  streamMenu={streamMenu}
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
              {tab === "家庭健康" && <FamilyHealthPage onRecipe={setDetailRecipeId} />}
              {tab === "家庭食材" && <FridgePage />}
              {tab === "我的厨房" && <KitchenPage />}
              {tab === "膳食计划" && <PlanPage openPlan={openPlan} onNewChat={() => { resetSingleConversation(); go("单人规划"); }}/>}
              {tab === "购物清单" && <ShoppingPage key={entryId} initialId={entryId} onSelect={id=>go("购物清单",id)}/>}
              {tab === "我的方案" && (entryId ? <PlanDetailPage key={entryId} id={entryId} openPlan={openPlan} back={()=>go("我的方案")} onRecipe={setDetailRecipeId} openShopping={id=>go("购物清单",id)}/> : <SavedPlansPage open={openPlan}/>)}
              {tab === "我的收藏" && <FavoritesPage revision={favoriteRevision} onRecipe={setDetailRecipeId} />}
              {tab === "个人档案" && <MyProfilePage />}
              {tab === "营养报告" && <Suspense fallback={<div className="report-loading">正在加载报告中心…</div>}><NutritionReportPage go={(page) => go(page as Tab)} /></Suspense>}
              {tab === "仪表盘" && <AdminDashboardPage />}
              {tab === "健康规则" && <AdminHealthRulesPage />}
              {tab === "场景设置" && <AdminScenariosPage />}
              {tab === "用户管理" && <AdminUsersPage />}
              {tab === "菜谱管理" && (
                <AdminRecipesPage onRecipe={setDetailRecipeId} />
              )}
              {tab === "系统日志" && <AdminLogsPage />}
              {tab === "菜谱库" && (
                <RecipeLibrary
                  recipes={recipes}
                  total={recipeTotal}
                  page={listing.page}
                  setPage={(page:number)=>setListing(previous=>({...previous,page}))}
                  query={recipeQuery}
                  setQuery={setRecipeQuery}
                  search={(query:string)=>setListing(previous=>({...previous,query:query.trim(),page:1}))}
                  appliedQuery={listing.query}
                  graphTarget={graphTarget}
                  loading={recipeLoading}
                  error={recipeError}
                  onDetail={setDetailRecipeId}
                  canManage={account.role === "ADMIN"}
                />
              )}
              {tab === "评测中心" && (
                <Evaluation data={evaluation} error={evaluationError} onRetry={() => setEvaluationRevision((n) => n + 1)} />
              )}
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
          key={detailRecipeId} onFavoriteChange={()=>setFavoriteRevision(r=>r+1)}
          openShopping={account.role==="USER" ? id=>{setDetailRecipeId("");go("购物清单",id);} : undefined}
          recipeId={detailRecipeId}
          close={() => setDetailRecipeId("")}
          openGraph={(name) => {
            setGraphTarget({query:name});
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
        src={`${import.meta.env.BASE_URL}home.html?v=${visit}`}
        title="方太膳食智研品牌首页"
      />
    </main>
  );
}
function WorkspaceNavigation({items,active,go}: {
  items:{name:Tab; icon:typeof Home}[]; active:Tab; go:(tab:Tab)=>void;
}) {
  const [expanded,setExpanded]=useState(false);
  const root=useRef<HTMLDivElement>(null);
  const nav=useRef<HTMLElement>(null);
  const trigger=useRef<HTMLButtonElement>(null);
  useEffect(()=>{
    if(expanded || !nav.current) return;
    const list=nav.current;
    const reveal=()=>{
      if(list.scrollWidth<=list.clientWidth) return;
      const item=list.querySelector<HTMLElement>('[aria-current="page"]');
      if(item) list.scrollLeft+=item.getBoundingClientRect().left-list.getBoundingClientRect().left;
    };
    const observer=new ResizeObserver(reveal); observer.observe(list); reveal();
    return ()=>observer.disconnect();
  },[active,expanded]);
  useEffect(()=>{
    if(!expanded) return;
    nav.current?.querySelector<HTMLElement>('[aria-current="page"]')?.focus();
    const dismiss=(event:PointerEvent)=>{if(!root.current?.contains(event.target as Node))setExpanded(false);};
    const escape=(event:KeyboardEvent)=>{
      if(event.key==="Escape"){setExpanded(false);trigger.current?.focus();}
    };
    const desktop=matchMedia("(min-width:841px)");
    const resize=()=>{if(desktop.matches)setExpanded(false);};
    document.addEventListener("pointerdown",dismiss); document.addEventListener("keydown",escape);
    desktop.addEventListener("change",resize);
    return ()=>{document.removeEventListener("pointerdown",dismiss);document.removeEventListener("keydown",escape);desktop.removeEventListener("change",resize);};
  },[expanded]);
  return <div ref={root} className={`workspace-nav${expanded ? " expanded" : ""}`}>
    <nav className="nav-list" id="workspace-nav-list" ref={nav} aria-label="主导航">
      {items.map(({name,icon:Icon})=><button key={name} className={`nav-item${active===name ? " active" : ""}`}
        aria-current={active===name ? "page" : undefined} onClick={()=>{setExpanded(false);go(name);}}>
        <Icon aria-hidden="true"/><span>{labelOf(name)}</span>
      </button>)}
    </nav>
    <button className="nav-expand" ref={trigger} aria-label={expanded ? "收起全部功能" : "展开全部功能"}
      aria-expanded={expanded} aria-controls="workspace-nav-list" onClick={()=>setExpanded(!expanded)}>
      {expanded ? <X aria-hidden="true"/> : <LayoutGrid aria-hidden="true"/>}
      <span>{expanded ? "收起" : "全部"}</span>
    </button>
  </div>
}
function ViewHead({
  title,
  description,
  badge,
}: {
  title: string;
  description?: string;
  badge?: string;
}) {
  return (
    <div className="view-head">
      <div>
        <h1>{title}</h1>
        {description && <p>{description}</p>}
      </div>
      {badge && <span className="head-chip">
        <i />
        {badge}
      </span>}
    </div>
  );
}
function TopActions({
  go,
  account,
  signOut,
  onModelChange,
}: {
  go: (tab: Tab) => void;
  account: Account;
  signOut: () => void;
  onModelChange: () => void;
}) {
  const [open, setOpen] = useState<"search" | "notice" | "account" | "model" | null>(
      null,
    ),
    [query, setQuery] = useState("");
  const root = useRef<HTMLDivElement>(null);
  const pages=(account.role==="ADMIN" ? adminRoutes : userRoutes).map(route=>route.name);
  const results = pages.filter((page) =>
    (page === "菜谱库" ? "菜谱库 菜谱知识库" : page).includes(query.trim()),
  );
  useEffect(() => {
    const close = (event: PointerEvent) => {
        if (root.current && !root.current.contains(event.target as Node))
          setOpen(null);
      },
      escape = (event: KeyboardEvent) => {
        if(event.key !== "Escape") return;
        const trigger=root.current?.querySelector<HTMLButtonElement>('button[aria-expanded="true"]');
        if(trigger){setOpen(null);trigger.focus();}
      };
    addEventListener("pointerdown", close);
    addEventListener("keydown", escape);
    return () => {
      removeEventListener("pointerdown", close);
      removeEventListener("keydown", escape);
    };
  }, []);
  const toggle = (next: "search" | "notice" | "account" | "model") =>
    setOpen((current) => (current === next ? null : next));
  const navigate = (page: Tab) => {
    go(page);
    setOpen(null);
    setQuery("");
  };
  return (
    <div className="top-actions" ref={root}>
      <ModelSourceSwitch key={account.id} account={account} open={open === "model"}
        toggle={() => toggle("model")} onChange={onModelChange} />
      <button
        className={`icon-btn ${open === "search" ? "active" : ""}`}
        aria-label="全局搜索"
        title="全局搜索"
        aria-expanded={open === "search"}
        aria-controls="global-search-panel"
        onClick={() => toggle("search")}
      >
        <Search />
      </button>
      <button
        className={`icon-btn ${open === "notice" ? "active" : ""}`}
        aria-label="消息中心"
        title="消息中心"
        aria-expanded={open === "notice"}
        aria-controls="notice-panel"
        onClick={() => toggle("notice")}
      >
        <Bell />
      </button>
      <button
        className={`avatar-btn ${open === "account" ? "active" : ""}`}
        aria-label="打开账户菜单"
        title="账户菜单"
        aria-expanded={open === "account"}
        aria-controls="account-panel"
        onClick={() => toggle("account")}
      >
        {account.username.slice(0, 1).toUpperCase()}
      </button>
      {open && open !== "model" && (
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
            <button onClick={() => {
              root.current?.querySelector<HTMLButtonElement>('button[aria-expanded="true"]')?.focus();setOpen(null);
            }} aria-label="关闭">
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
                  aria-label="搜索功能名称"
                  placeholder={account.role==="ADMIN" ? "搜索菜谱管理、用户管理等功能" : "搜索家庭健康、菜谱等功能"}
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
                {account.role === "ADMIN" ? "管理仪表盘" : "账户与档案"}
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
  const engine = stats.llm === "DeepSeekProvider" ? "DeepSeek" : stats.llm === "QwenProvider" ? "千问" : "模型";
  return (
    <>
      <ViewHead
        title="今天想吃点什么？"
        description="从我的身体状态和这一餐的想法出发，找到安全、真实又合口味的选择。"
        badge={stats.llm_configured ? `${engine}引擎已配置` : "智能引擎待连接"}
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
          value={stats.llm_configured ? engine : "未连接"}
          detail={
            stats.llm_configured ? stats.llm_intent_model : "请配置有效访问密钥"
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
              detail="个人与家庭共餐对话均可追加要求、换菜或回到上一版"
            />
            <ActivityRow
              icon={<Users />}
              title="家庭共餐对话"
              detail="选择本次用餐的家人，结合成员档案安排一桌菜"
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
            ? `健康状态：${joinText(user.特殊人群) || "普通健康"}；需要避开：${joinText(user.过敏食材) || "无"}`
            : "稍候片刻"}
        </small>
      </span>
    </div>
  );
}
function SinglePlanner(p: any) {
  // 流式过程中菜单先到：合并进 data，菜品板立即显示
  const boardData = p.streamMenu
    ? { ...(p.data || {}), menu: p.streamMenu, current_menu: p.streamMenu }
    : p.data;
  return (
    <div className="single-planner-view">
      <ViewHead title="安排我的这一餐" />
      <div className="chat-layout planner-layout">
        <PlanningChat
          context={
            <div className="chat-user">
              <div className="planning-chat-heading">
                <div><b>我的健康边界</b><small>本次推荐只使用当前账号的档案</small></div>
                <div className="chat-head-actions">
                  <button
                    type="button"
                    className={"verbosity-toggle" + (p.brief === false ? " is-detail" : "")}
                    onClick={() => p.onToggleBrief?.(!p.brief)}
                    title="切换回答详略：简洁更快，详细更完整"
                  >
                    {p.brief === false ? "详细" : "简洁"}
                  </button>
                  <button type="button" className="new-planning-chat" onClick={p.onNewChat}><MessageSquarePlus aria-hidden="true"/>开启新对话</button>
                </div>
              </div>
              {p.profileError ? <div className="profile-retry" role="alert">
                <span>{p.profileError}</span><button onClick={p.retryProfile}>重新读取档案</button>
              </div> : <UserChoice users={asList(p.users)} />}
            </div>
          }
          messages={p.messages}
          loading={p.loading}
          canSend={p.users.length>0}
          query={p.query}
          setQuery={p.setQuery}
          run={p.run}
          brief={p.brief}
          onToggleBrief={p.onToggleBrief}
          steps={p.steps}
          stepsOpen={p.stepsOpen}
          onToggleSteps={p.onToggleSteps}
          welcomeTitle="今天想吃点什么？"
          welcomeText="我会结合你的健康情况、忌口、现有食材和时间来安排。"
          placeholder="例如：今晚清淡一点，半小时内能做好…"
          quick={SINGLE_PLANNER_PROMPTS}
        />
        <ConversationBoard
          data={boardData}
          profileActive={p.users.length > 0}
          onDetail={p.onDetail}
          onReplace={p.onReplace}
          onRemoveConstraint={p.onRemoveConstraint}
        />
      </div>
    </div>
  );
}
function PlanningChat(p: any) {
  const messagesRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const node = messagesRef.current;
    if (node) node.scrollTo({ top: node.scrollHeight, behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth" });
  }, [p.messages, p.loading]);
  return (
    <article className="chat-panel glass" aria-busy={Boolean(p.loading)}>
      {p.context}
      <div className="messages" ref={messagesRef} role="log" aria-label="规划对话">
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
        {asList(p.steps).length > 0 && (
          <div
            className={"think-steps" + (p.loading ? " is-live" : " is-done") + (p.stepsOpen ? " is-open" : "")}
            onClick={() => p.onToggleSteps?.(!p.stepsOpen)}
            role="button"
            tabIndex={0}
            aria-label="处理步骤"
          >
            <div className="think-head">
              <span className="think-dot" aria-hidden="true" />
              {p.loading
                ? asList(p.steps)[asList(p.steps).length - 1]
                : `已完成 ${asList(p.steps).length} 步`}
              <span className="think-caret" aria-hidden="true">{p.stepsOpen ? "▾" : "▸"}</span>
            </div>
            {p.stepsOpen && (
              <ol className="think-list">
                {asList(p.steps).map((label: any, i: number) => (
                  <li key={i}>{asText(label)}</li>
                ))}
              </ol>
            )}
          </div>
        )}
        {p.loading && asList(p.steps).length === 0 && (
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
          aria-label="这一餐的需求"
          value={asText(p.query)}
          onChange={(e) => p.setQuery(e.target.value)}
          onKeyDown={(e) => {
            if (p.canSend && e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing && e.nativeEvent.keyCode !== 229) {
              e.preventDefault();
              p.run();
            }
          }}
          placeholder={p.placeholder}
        />
        <button
          className="send"
          onClick={p.run}
          disabled={p.loading || !p.canSend || !asText(p.query).trim()}
          aria-label="发送消息"
        >
          <Send />
        </button>
      </div>
    </article>
  );
}
function ConversationBoard({ data, profileActive, onDetail, onReplace, onRemoveConstraint }: any) {
  if (!data)
    return (
      <article className="menu-board glass">
        <div className="board-head">
          <div>
            <h2>当前菜单</h2>
            <p>确定合适的菜会尽量保留，只调整真正需要变化的部分</p>
          </div>
          {profileActive && (
            <div className="board-head-badges">
              <span className="head-chip board-profile-chip">
                <i />
                我的健康档案已生效
              </span>
            </div>
          )}
        </div>
        <div className="empty-board">
          <Utensils />
          <h3>从一句话开始</h3>
          <p>告诉我餐次、口味、时间或现有食材，菜单会在这里出现。</p>
        </div>
      </article>
    );
  const balance = data.meal_analysis?.dish_balance;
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
        <div className="board-head-badges">
          {profileActive && (
            <span className="head-chip board-profile-chip">
              <i />
              我的健康档案已生效
            </span>
          )}
          <span className="board-version-chip">第 {Number(data.menu_version) || 1} 版</span>
        </div>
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
      <MealIntake plan={data.intake_plan} />
      {balance && (
        <div className="meal-balance">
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
        {data.constraint_validation?.max_total_time_minutes > 0 && data.constraint_validation.total_time_passed && (
          <p className="meal-time-match">整餐预计 {data.constraint_validation.estimated_total_minutes} 分钟，符合 {data.constraint_validation.max_total_time_minutes} 分钟内的要求</p>
        )}
        {asList(data.current_menu).map((dish: any, index: number) => (
          <article
            className="menu-dish product-menu-dish"
            key={asText(dish?.recipe_id, String(index))}
            style={{ "--delay": `${index * 55}ms` } as React.CSSProperties}
          >
            <img
              src={
                dish.image?.thumbnail_url || dish.image?.url ||
                "/assets/images/recipes/recipe-placeholder.svg"
              }
              alt={`${asText(dish?.name)}配图`}
            />
            <div>
              <div className="dish-title-line"><h3>{asText(dish?.name, "未命名菜品")}</h3><DishRequirements labels={dish.matched_requirements}/></div>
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
    [error, setError] = useState(""),
    [selectedId, setSelectedId] = useState(""),
    [relation, setRelation] = useState("ALL");
  const load = async (signal?:AbortSignal) => {
    setLoading(true);
    setError("");
    try {
      const nextStatus = await api("/api/v1/knowledge-graph/status", {signal});
      if(signal?.aborted) return;
      setStatus(nextStatus);
      if (nextStatus.connected && Number(nextStatus.recipes) > 0) {
        const graph = (await api(
          `/api/v1/knowledge-graph?query=${encodeURIComponent(query)}&recipe_limit=12&edge_limit=88`,
          {signal},
        )) as GraphPayload;
        if(signal?.aborted) return;
        setData(graph);
        setSelectedId(
          graph.nodes.find((node) => node.type === "recipe")?.id || "",
        );
      } else setData(undefined);
    } catch (reason: any) {
      if(!signal?.aborted) setError(reason.message);
    } finally {
      if(!signal?.aborted) setLoading(false);
    }
  };
  useEffect(() => {
    const controller=new AbortController();
    void load(controller.signal);
    return ()=>controller.abort();
  }, [refreshKey]);
  if (loading)
    return (
      <div className="graph-loading">
        <i className="loader" />
        <b>正在连接 Neo4j</b>
        <span>读取菜谱、食材、标签与烹饪方式关系…</span>
      </div>
    );
  if(error) return <div className="library-empty glass" role="alert">
    <Network aria-hidden="true"/><h2>图谱加载失败</h2><p>{error}</p>
    <button onClick={()=>load()}>重新加载图谱</button>
  </div>;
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
          <button className="graph-secondary" onClick={()=>load()}>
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

function RecipeLibrary(p: any) {
  const total = Number(p.total) || 0,
    pages = Math.ceil(total / RECIPE_PAGE_SIZE),
    [mode, setMode] = useState<"list" | "graph">("list"),
    [graphSearch,setGraphSearch] = useState({query:"", revision:0});
  const toolbar=useRef<HTMLFormElement>(null);
  const explore=(query:string)=>setGraphSearch(current=>({query:query.trim(),revision:current.revision+1}));
  useEffect(()=>{
    if(p.graphTarget) { setMode("graph"); explore(p.graphTarget.query); }
  },[p.graphTarget]);
  const search = () =>
    mode === "list" ? p.search(p.query) : explore(p.query);
  const pageTo=(page:number)=>{
    p.setPage(page);
    toolbar.current?.scrollIntoView({block:"start",behavior:"instant"});
  };
  return (
    <>
      <header className="catalog-heading">
      <h1>菜谱知识库</h1>
      <div
        className="library-mode"
        role="group"
        aria-label="菜谱知识库显示模式"
      >
        <button
          className={mode === "list" ? "active" : ""}
          aria-pressed={mode === "list"}
          onClick={() => {setMode("list"); p.setQuery(p.appliedQuery);}}
        >
          <List />
          菜谱列表
        </button>
        <button
          className={mode === "graph" ? "active" : ""}
          aria-pressed={mode === "graph"}
          onClick={() => {
            setMode("graph");
            explore(p.query);
          }}
        >
          <Network />
          知识图谱
        </button>
      </div>
      </header>
      <form ref={toolbar} className="toolbar recipe-toolbar" role="search" aria-label="搜索菜谱知识库" onSubmit={event=>{event.preventDefault();search();}}>
        <div className="searchbox">
          <Search />
          <input
            value={asText(p.query)}
            onChange={(e) => p.setQuery(e.target.value)}
            aria-label={mode === "list" ? "搜索菜名、食材或标签" : "搜索图谱中的菜名或食材"}
            placeholder={
              mode === "list"
                ? "搜索菜名、食材或标签"
                : "输入菜名或食材，探索关联网络"
            }
          />
        </div>
        <button type="submit" className="filter-btn">
          <Search />
          {mode === "list" ? "搜索" : "探索图谱"}
        </button>
        {mode==="list" && !p.error && !p.loading && <span className="total-count" role="status">{p.appliedQuery ? "找到" : "共"} {total.toLocaleString()} 道</span>}
      </form>
      {mode === "list" ? (
        <>
          {p.loading ? (
            <div className="catalog-loading" role="status">
              <i className="loader" />
              <span>正在查找菜谱…</span>
            </div>
          ) : p.error || !total ? (
            <div className="library-empty glass" role={p.error ? "alert" : "status"}>
              <Search aria-hidden="true"/>
              <h2>{p.error ? "菜谱加载失败" : "没有找到相关菜谱"}</h2>
              <p>{p.error || (p.appliedQuery ? `试试其他菜名或食材，或清除“${p.appliedQuery}”查看全部菜谱。` : "菜谱库暂时还没有内容。")}</p>
              {(p.error || p.appliedQuery) && <button onClick={()=>{
                const query=p.error ? p.appliedQuery : ""; p.setQuery(query); p.search(query);
              }}>{p.error ? "重新加载" : "查看全部菜谱"}</button>}
            </div>
          ) : (
            <div className="recipe-grid recipe-list-grid">
              {asList(p.recipes).map((r: any, i: number) => (
                <article
                  className="library-card glass"
                  key={asText(r?.recipe_id, String(i))}
                  style={
                    {
                      "--delay": `${Math.min(i, 7) * 25}ms`,
                      "--tone": [`#164d40`, `#6a4228`, `#305b3c`, `#4f695d`][
                        i % 4
                      ],
                    } as React.CSSProperties
                  }
                >
                  <div className="dish-visual recipe-photo">
                    <img
                      src={
                        r.image?.thumbnail_url || r.image?.url ||
                        "/assets/images/recipes/recipe-placeholder.svg"
                      }
                      alt=""
                      decoding="async"
                      onError={event=>{
                        const fallback="/assets/images/recipes/recipe-placeholder.svg";
                        if(event.currentTarget.getAttribute("src") !== fallback) event.currentTarget.src=fallback;
                      }}
                      width="362"
                      height="362"
                      loading="lazy"
                    />
                    {r.image?.kind === "illustration" && <span className="recipe-image-label">成品示意图</span>}
                    {Number(r.estimated_minutes)>0 && <em><Clock3 aria-hidden="true"/>{r.estimated_minutes} 分钟</em>}
                  </div>
                  <div className="library-body">
                    <h2>{asText(r?.name, "未命名菜品")}</h2>
                    <p>{[joinText(r.cooking_methods),joinText(r.taste_tags),joinText(r.meal_types)].filter(Boolean).join(" · ") || asText(r.description) || joinText(r.ingredients)}</p>
                    <footer>
                      {r.ingredient_readiness?.summary && <span className="library-readiness">
                        <Refrigerator aria-hidden="true"/>{r.ingredient_readiness.summary}
                      </span>}
                      <button onClick={() => p.onDetail(r.recipe_id)} aria-label={`查看详情：${asText(r.name)}`}>
                        查看详情 <ChevronRight aria-hidden="true"/>
                      </button>
                    </footer>
                  </div>
                </article>
              ))}
            </div>
          )}
          {pages>1 && !p.loading && !p.error && <nav className="pagination" aria-label="菜谱分页">
            <button
              disabled={p.page <= 1}
              onClick={() => pageTo(p.page - 1)}
              aria-label="上一页"
            >
              <ChevronLeft />
            </button>
            <span>
              第 <select value={p.page} aria-label="跳至菜谱页" onChange={event=>pageTo(Number(event.target.value))}>
                {Array.from({length:pages},(_,i)=><option key={i+1} value={i+1}>{i+1}</option>)}
              </select> / {pages} 页
            </span>
            <button
              disabled={p.page >= pages}
              onClick={() => pageTo(p.page + 1)}
              aria-label="下一页"
            >
              <ChevronRight />
            </button>
          </nav>}
        </>
      ) : (
        <KnowledgeGraphPanel
          key={graphSearch.revision}
          query={graphSearch.query}
          refreshKey={graphSearch.revision}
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
type FailedDialogueCase = {
  case_id: string | number;
  turns: { turn: number; reasons: string[] }[];
};

const reviewReasons: Record<string, string> = {
  "主食蛋白质蔬菜结构": "主食、蛋白质来源和蔬菜的搭配未满足餐盘结构要求",
  "成员口味覆盖": "菜单未覆盖全部成员的口味要求",
};

function Evaluation({ data, error, onRetry }: { data: any; error: string; onRetry: () => void }) {
  const description = "查看家庭膳食规划的测试范围、逐轮结果和响应时间。";
  if (error || !data || data.status === "not_run") {
    const loading = !error && !data;
    return (
      <>
        <ViewHead title="可信评测中心" description={description} />
        <div className="glass evaluation-state" role={error ? "alert" : "status"}>
          {loading && <i className="loader" />}
          <strong>{error ? "评测报告读取失败" : loading ? "正在读取最新评测报告…" : "尚无评测报告"}</strong>
          {error && <p>{error}</p>}
          {!loading && <button type="button" onClick={onRetry}><RefreshCw size={16} />重新读取</button>}
        </div>
      </>
    );
  }
  const competition = data.competition ?? {}, quality = data.data_quality ?? {};
  const safety = data.safety ?? {}, dialogue = data.conversation ?? {}, meal = data.nutrition ?? {};
  const intakeStudy = data.nutrition_acceptance;
  const intakeResults = intakeStudy?.summary?.nutrition_requested;
  const timing = data.performance_ms ?? {}, external = timing.external_llm ?? {};
  const conflicts = dialogue.conflict_detection ?? {};
  const percent = (value: unknown) => {
    const num = toPercent(value);
    return num === null ? "未测" : `${Number(num.toFixed(2))}%`;
  };
  const elapsed = (value: unknown) =>
    typeof value === "number" && Number.isFinite(value) ? `${value.toFixed(2)} ms` : "未测";
  const count = (value: unknown) => typeof value === "number" && Number.isFinite(value) ? value : "—";
  const pair = (passed: unknown, total: unknown) => `${count(passed)} / ${count(total)}`;
  const officialTotal = competition.official_cases ?? quality.dialog_cases;
  const failed: FailedDialogueCase[] | null = Array.isArray(competition.official_failed_cases)
    ? competition.official_failed_cases : null;
  const externalMeasured = external.measured === true;
  const source = timing.radar_score_source;
  // 测评中心统一显示 Qwen，不再区分具体模型版本与历史报告里的 DeepSeek 标记
  const measuredEngine = "Qwen";
  const performanceLabel = source === "EXTERNAL_QWEN" || source === "EXTERNAL_DEEPSEEK" ? `${measuredEngine}性能`
    : source === "LOCAL_APPLICATION" ? "本地性能" : "性能";
  const performanceScore = toPercent(timing.radar_score ?? timing.application_score);
  const coverage = toPercent(data.household?.user_coverage);
  const mean = (values: (number | null)[]) => {
    const present = values.filter((v): v is number => v !== null);
    return present.length ? present.reduce((a, b) => a + b, 0) / present.length : null;
  };
  const nutrition = toPercent(meal.average_structure_score);
  const balanced = typeof meal.menus_evaluated === "number" && typeof meal.balanced_menu_rate === "number"
    ? Math.round(meal.menus_evaluated * meal.balanced_menu_rate) : null;
  const radarLabels = ["安全", "真实性", "家庭共餐", "营养结构", "对话", performanceLabel];
  const radarValues = [
    toPercent(safety.hard_constraint_satisfaction_rate), toPercent(data.recipe_authenticity_rate),
    mean([coverage, toPercent(data.household?.taste_diversity)]), nutrition,
    mean([dialogue.constraint_retention_rate, dialogue.context_consistency, dialogue.minimal_change_score].map(toPercent)),
    performanceScore,
  ];
  const date = new Date(data.generated_at);
  const badge = data.generated_at && Number.isFinite(date.getTime())
    ? `北京时间 ${date.toLocaleString("zh-CN", { timeZone: "Asia/Shanghai", hour12: false })}` : undefined;
  const score = observedScore(data);
  return (
    <section className="evaluation-report">
      <ViewHead title="可信评测中心" description={description} badge={badge} />
      <article className="eval-hero glass">
        <div>
          <h2>家庭膳食规划评测</h2>
          <p>本次评测使用 {count(quality.total_recipes)} 道菜谱和 {count(competition.profiles_loaded ?? quality.users)} 份测试档案。综合分取已测指标的算术均值。</p>
        </div>
        <div><strong>{score ?? "—"}</strong><span>/ 100<br />已测指标均值</span></div>
      </article>

      <div className="eval-grid">
        <article className="metric-panel glass evaluation-dialogue">
          <div className="panel-head"><h2>正式对话复盘</h2><span className="evaluation-badge">{percent(competition.official_dialog_pass_rate)} 通过</span></div>
          <p className="evaluation-tally"><b>{pair(competition.official_passed, officialTotal)}</b> 组通过 <span>共 {count(competition.official_turns)} 轮</span></p>
          <p className="evaluation-source">{competition.official_scope || "正式对话用例逐轮检查菜单与约束"}。一组内每轮都通过才计为通过。</p>
          {failed && failed.length > 0 && (
            <>
              <h3>未通过的 {failed.length} 组对话</h3>
              <ul className="evaluation-cases">{failed.map((item) => (
                <li key={item.case_id}>
                  <b>用例 {item.case_id}</b>
                  <ul>{item.turns.map((turn) => (
                    <li key={turn.turn}><strong>第 {turn.turn} 轮</strong><span>{turn.reasons.map((r) => reviewReasons[r] || r).join("、")}</span></li>
                  ))}</ul>
                </li>
              ))}</ul>
            </>
          )}
          {failed?.length === 0 && <p className="evaluation-source">全部用例均已通过。</p>}
          {!failed && <p className="evaluation-source">本次报告未记录逐轮失败明细。</p>}
        </article>

        <article className="metric-panel glass">
          <div className="panel-head"><h2>评测样本</h2></div>
          <dl className="evaluation-facts">
            <div><dt>扩展指令变体</dt><dd><b>{pair(competition.extended_passed, competition.extended_cases)} 条通过</b><p>{competition.extended_scope || "检查扩展指令的解析结果"}</p></dd></div>
            <div><dt>独立冲突测试</dt><dd><b>{count(conflicts.cases)} 组 · 准确率 {percent(conflicts.accuracy)}</b><p>{count(conflicts.positive_cases)} 组存在冲突，{count(conflicts.negative_cases)} 组无冲突</p></dd></div>
            <div><dt>档案安全扫描</dt><dd><b>{count(competition.profile_sweep)} 份 · 满足率 {percent(safety.hard_constraint_satisfaction_rate)}</b><p>过敏违规 {count(safety.allergen_violation_count)} 项，忌口违规 {count(safety.taboo_violation_count)} 项，执行异常 {count(safety.exceptions)} 项</p></dd></div>
            <div><dt>家庭共餐</dt><dd><b>成员覆盖率 {percent(data.household?.user_coverage)}</b><p>使用测试档案组成的四口之家，检查同一桌晚餐能否覆盖每位成员。</p></dd></div>
            <div><dt>菜谱来源数据</dt><dd><b>{count(quality.total_recipes)} 道 · {count(quality.unique_names)} 个菜名</b><p>{count(quality.missing_ingredients)} 条缺食材，{count(quality.missing_steps)} 条缺步骤，{count(quality.missing_label)} 条缺标签</p></dd></div>
          </dl>
        </article>

        <article className="metric-panel glass">
          <div className="panel-head"><h2>均衡餐盘</h2><span className="evaluation-badge">{percent(meal.balanced_menu_rate)} 达标</span></div>
          <p className="evaluation-tally"><b>{pair(balanced, meal.menus_evaluated)}</b> 套达标</p>
          <p className="evaluation-source">汇总个人推荐、正式对话和家庭共餐菜单。逐套检查主食、蛋白质来源与蔬菜的搭配。</p>
          <Metric label="主食覆盖率" value={toPercent(meal.category_coverage?.staple)} />
          <Metric label="蛋白质来源覆盖率" value={toPercent(meal.category_coverage?.protein)} />
          <Metric label="蔬菜覆盖率" value={toPercent(meal.category_coverage?.vegetable)} />
          <Metric label="平均结构得分" value={nutrition} />
          {intakeResults ? <div className="evaluation-note">
            <b>个人营养定量专项</b>
            <p>{String(intakeStudy.generated_at).slice(0, 10)} · {intakeResults.menus} 份档案，同一条营养均衡晚餐需求</p>
            <p>完整估算 {intakeResults.intake_status.complete ?? 0} 餐，可计算目标偏差 {intakeResults.evaluable_targets} 餐，其中 {intakeResults.within_all_assessed_ranges} 餐各项均在参考范围内。</p>
            {intakeStudy.protocol?.summary && <p>正式接口用固定晚餐意图完成 {intakeStudy.protocol.attempts} 次复测，{intakeStudy.protocol.summary.intake_status.complete ?? 0} 餐可完整估算，{intakeStudy.protocol.summary.evaluable_targets} 餐可比较个人目标。</p>}
          </div> : meal.quantitative_available === false && <p className="evaluation-note">{meal.quantitative_reason || "本次仅评价餐盘结构。"}</p>}
        </article>

        <article className="metric-panel glass">
          <div className="panel-head"><h2>响应性能</h2><span className="evaluation-badge">{performanceLabel}计分</span></div>
          <dl className="evaluation-facts">
            <div><dt>本地应用</dt><dd><b>{timing.measured ? count(timing.sample_count) + " 次测量" : "未测"}</b><p>个人推荐单轮 P95 为 {elapsed(timing.application?.p95)}，正式对话每轮平均 {elapsed(timing.multi_turn_average)}。</p></dd></div>
            <div><dt>{externalMeasured ? measuredEngine : "模型"}流式响应</dt><dd><b>{externalMeasured ? `${count(external.sample_count)} 次请求` : "未测"}</b><p>{externalMeasured ? `${measuredEngine} · 首个 Token 的 P95 为 ${elapsed(external.ttft_ms?.p95)}。` : external.reason || "本次报告未记录外部模型测量。"}</p></dd></div>
            {externalMeasured && <div><dt>{measuredEngine}规划会话</dt><dd><b>{count(external.sample_count)} 轮对话</b><p>{measuredEngine} · 从请求到完成规划的 P95 为 {elapsed(external.end_to_end_ms?.p95)}，平均 {elapsed(external.end_to_end_ms?.avg)}。</p></dd></div>}
          </dl>
          <p className="evaluation-note">{externalMeasured ? `性能得分汇总${measuredEngine}流式首 Token 的 P95、规划会话端到端 P95 及平均耗时。` : source === "LOCAL_APPLICATION" ? "性能得分来自本地单轮推荐的 P95 和本地对话每轮平均耗时。" : "本次报告未单列性能得分来源。"}</p>
        </article>

        <article className="metric-panel glass">
          <div className="panel-head"><h2>核心评测指标</h2></div>
          <Metric label="硬约束满足率" value={radarValues[0]} />
          <Metric label="菜谱真实性" value={radarValues[1]} />
          <Metric label="正式对话通过率" value={toPercent(competition.official_dialog_pass_rate)} />
          <Metric label="扩展指令通过率" value={toPercent(competition.extended_dialog_pass_rate)} />
          <Metric label="冲突检测准确率" value={toPercent(conflicts.accuracy ?? dialogue.conflict_detection_rate)} />
          <Metric label="家庭成员覆盖率" value={coverage} />
          <Metric label="数据字段完整度" value={dataCompleteness(data)} />
        </article>
        <article className="metric-panel glass radar-panel">
          <div className="panel-head"><h2>能力雷达</h2></div>
          <svg viewBox="0 0 260 240" className="radar" role="img" aria-label="六项能力雷达图，具体指标列于图下">
            <g transform="translate(130 118)">
              <polygon points="0,-90 78,-45 78,45 0,90 -78,45 -78,-45" />
              <polygon points="0,-60 52,-30 52,30 0,60 -52,30 -52,-30" />
              <path d="M0-90V90M-78-45 78 45M78-45-78 45" />
              {radarValues.every((v) => v !== null) && <polygon className="radar-shape" points={radarPoints(radarValues)} />}
              <text x="0" y="-103" textAnchor="middle">安全</text><text x="88" y="-47">真实性</text>
              <text x="88" y="52">家庭共餐</text><text x="0" y="108" textAnchor="middle">营养</text>
              <text x="-112" y="52">对话</text><text x="-110" y="-47">性能</text>
            </g>
          </svg>
          <div className="radar-values">{radarLabels.map((label, index) => (
            <span key={label}><b>{label}</b>{radarValues[index] === null ? "未测" : `${radarValues[index]!.toFixed(1)}%`}</span>
          ))}</div>
          <p className="evaluation-source">家庭共餐取成员覆盖与口味多样性均值。对话取约束保留、上下文一致与最小改动三项均值。</p>
        </article>
      </div>
    </section>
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

document.getElementById("boot-hint")?.remove();
createRoot(document.getElementById("root")!).render(<App />);
