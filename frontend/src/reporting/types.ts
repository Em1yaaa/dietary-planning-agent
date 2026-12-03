export type Structure = {
  meal_count: number;
  dish_count: number;
  role_counts: { key: string; name: string; count: number; dishes: string[] }[];
  radar: { name: string; covered: number; total: number | null; ratio: number }[];
  daily_trend: { date: string; meal_count: number; vegetable_meals: number; protein_meals: number; dish_count: number }[];
  method_counts: { name: string; count: number }[];
  repeated_dishes: { name: string; count: number }[];
  repeat_rate: number;
  ingredient_count: number;
  ingredient_categories: { name: string; count: number }[];
  protein_sources: { name: string; count: number }[];
  issues: { title: string; evidence: string; suggestion: string }[];
  summary: string;
  reference?: string;
};

export type Meal = {
  id: string;
  date: string;
  meal_type: string;
  recipe_ids: string[];
  source?: string;
  menu?: { name: string }[];
  structure?: { roles: string[]; missing_roles: string[]; recipes: { id: string; name: string; minutes: number | null }[] };
};

export type Plan = { id: string; title: string; days: number; start_date: string; meals?: Meal[] };
export type Execution = { id: string; plan_id: string; meal_id: string; date: string; status: "PENDING" | "DONE" | "SKIPPED" | "ADJUSTED"; feedback: string | null; updated_at: string };
export type Subject = { id: string; display_name: string; relationship: string; kind: "SELF" | "MEMBER"; household_id?: string; household_name?: string; goals?: string[]; allergies?: string[]; attention_count?: number };
export type PersonalData = {
  subject_id: string;
  profile: { display_name: string; relationship: string; age?: number | null; sex?: string | null; height_cm?: number | null; weight_kg?: number | null; bmi?: number | null; goals: string[]; allergies: string[]; dislikes: string[]; health_status: string[]; preferences?: string[]; activity_level?: string | null; reported_metrics?: Record<string, string> };
  metrics: { metric_code: string; metric_name: string; value_numeric: number | null; unit: string | null; abnormal_flag: string; confirmed_by_user: boolean; reference_low?: number | null; reference_high?: number | null; reference_text?: string | null; sample_date?: string | null }[];
  focus: { title: string; suggestion: string; basis: string }[];
  plans: Plan[];
  current_plan: Plan | null;
  today_meals: Meal[];
  meals?: Meal[];
  score_history?: ScoreDay[];
  structure: Structure;
  execution: Execution[];
  execution_summary: { completed: number; adjusted: number; skipped: number; recorded: number };
  data_note: string;
};
export type OverviewData = Pick<PersonalData, "profile" | "today_meals" | "current_plan" | "structure" | "execution_summary" | "data_note"> & {
  family_members: Subject[];
  recent_activity: { at: string; text: string; kind: string }[];
  report_count: number;
  attention_count: number;
};
export type Household = { id: string; name: string };
export type ScoreDay = { date: string; score: number; nutrition?:number; body?:number; exercise?:number; sleep?:number; coordination?:number };
export type HouseholdData = {
  subject_id: string;
  household: Household;
  members: ({ id: string } & Pick<PersonalData, "profile" | "metrics" | "focus" | "score_history">)[];
  score_history?: ScoreDay[];
  meals: Meal[];
  structure: Structure;
  goals: string[];
  allergies: string[];
  attention_count: number;
  data_note: string;
};
export const reportNames = {
  PERSONAL: "个人营养报告",
  HOUSEHOLD: "家庭营养报告",
  MEMBER: "家庭成员营养报告",
} as const;
export type ReportScope = keyof typeof reportNames;
export type ReportSummary = {
  report_id: string; report_type: ReportScope; subject_id: string; subject_name?: string;
  generated_at: string; source_version: string; version: number;
};
export type Report = ReportSummary & (
  {report_type: "PERSONAL" | "MEMBER"; snapshot_data: PersonalData} |
  {report_type: "HOUSEHOLD"; snapshot_data: HouseholdData}
);

export const mealOrder: Record<string, number> = { 早餐: 0, 午餐: 1, 晚餐: 2, 夜宵: 3 };
export const sortMeals = (meals: Meal[]) => [...meals].sort((a, b) => a.date.localeCompare(b.date) || (mealOrder[a.meal_type] ?? 9) - (mealOrder[b.meal_type] ?? 9));
export const formatDateTime = (value: string) => new Intl.DateTimeFormat("zh-CN", { dateStyle: "medium", timeStyle: "short" }).format(new Date(value));
