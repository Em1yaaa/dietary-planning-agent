import { ArrowUpRight } from "lucide-react";

type Member = { id: string; display_name: string; relationship: string; age?: number | null; member_type: string };
const colors = ["#146852", "#ae5542", "#456c96", "#946812", "#77578c", "#247684"];

export function memberType(relationship: string, age: number | null, saved?: string) {
  if (age != null) return age < 18 ? "CHILD" : age >= 60 ? "ELDERLY" : "ADULT";
  if (saved === "CHILD" || saved === "ELDERLY") return saved;
  if (/祖|爷爷|奶奶|外公|外婆/.test(relationship)) return "ELDERLY";
  return /儿子|女儿|孩子/.test(relationship) ? "CHILD" : "ADULT";
}

export type HealthScoreDay = {
  date: string; score: number; nutrition: number; exercise: number; sleep: number;
  body: number; habits: number; coordination: number; chronic: number; growth: number;
};

export function MemberScoreCard({member, history, days, index, domain, goals, disabled, selected, open}: {
  member: Member; history: HealthScoreDay[]; days: number; index: number; domain: [number,number]; goals: string; disabled: boolean; selected: boolean; open: () => void;
}) {
  const values = history.slice(-days), first = values[0], last = values[values.length - 1];
  const diff = last && first ? last.score - first.score : 0;
  const color = colors[index % colors.length], type = memberType(member.relationship, member.age ?? null, member.member_type);
  const avatar = type === "CHILD" ? (member.relationship === "女儿" ? "👧" : "🧒") :
    type === "ELDERLY" ? (/奶奶|外婆/.test(member.display_name) ? "👵" : "👴") :
    member.relationship === "母亲" ? "👩" : member.relationship === "父亲" ? "👨" : "🙂";
  const [low,high] = domain;
  const coords = values.map((d,i) => [24 + 212*i/Math.max(1, values.length-1), 6 + (high-d.score)/(high-low)*52]);
  return <button type="button" className={'member-score product-card' + (selected ? ' active' : '')}
    style={{'--member-color':color} as React.CSSProperties} onClick={open} disabled={disabled} aria-expanded={selected}>
    <span className="score-identity"><span className="score-avatar" aria-hidden="true">{avatar}</span>
      <span><b>{member.display_name}</b><small>{member.relationship}{member.age != null && ' · ' + member.age + '岁'}</small></span><ArrowUpRight /></span>
    <span className="score-number"><strong>{last?.score ?? '—'}</strong><span>个人健康分</span></span>
    {last && first ? <><span className="score-delta">{values.length === 1 ? '最新记录' : '近 ' + values.length + ' 天' + (diff === 0 ? '持平' : (diff > 0 ? '上升 ' : '下降 ') + Math.abs(diff) + ' 分')}</span>
    <svg viewBox="0 0 240 64" preserveAspectRatio="none" role="img" aria-label={member.display_name+'近'+values.length+'天健康分曲线，从'+first.score+'到'+last.score+'分'}>
      {[6,32,58].map(y=><line key={y} x1="24" x2="240" y1={y} y2={y} stroke="#dfdfd4" strokeDasharray="3 5"/>)}
      <g fill="#627066" fontSize="10"><text x="0" y="10">{high}</text><text x="0" y="61">{low}</text></g>
      <polygon points={coords.map(c=>c.join(',')).join(' ')+' 236,58 24,58'} fill="var(--member-color)" opacity=".07"/>
      <polyline points={coords.map(c=>c.join(',')).join(' ')} fill="none" stroke="var(--member-color)" strokeWidth="2.3" vectorEffect="non-scaling-stroke" strokeLinejoin="round"/>
      {coords.map(([x,y],i)=><circle key={values[i].date} cx={x} cy={y} r={i===values.length-1?3:2} fill="var(--member-color)" opacity={days===7||i===values.length-1?1:0}><title>{values[i].date} · {values[i].score} 分</title></circle>)}
    </svg>
    <span className="score-dates"><span>{first.date.slice(5).replace('-','/')}</span><span>{last.date.slice(5).replace('-','/')}</span></span></> : <span className="score-delta">暂无评分记录</span>}
    <span className="score-goals">{goals}</span>
  </button>;
}

export function MemberBreakdown({member, day}: {member: Member; day: HealthScoreDay}) {
  const kind = memberType(member.relationship,member.age ?? null,member.member_type);
  const metrics: [string,number][] = [["营养得分",day.nutrition],["运动得分",day.exercise],["作息得分",day.sleep],
    ["身体指标得分",day.body],["家庭协同得分",day.coordination]];
  if (kind==="ELDERLY") metrics.push(["慢病关注分",day.chronic]);
  if (kind==="CHILD") metrics.push(["生长发育分",day.growth]);
  return <div className="member-breakdown"><h3>个人综合健康分 <strong>{day.score}</strong></h3>
    <p>营养 40% · 身体 20% · 习惯 30% · 家庭协同 10%。习惯得分取运动和作息的平均值。</p>
    <dl>{metrics.map(([label,score])=><div key={label}><dt>{label}</dt><dd>{score}<small> / 100</small></dd></div>)}</dl>
  </div>;
}
