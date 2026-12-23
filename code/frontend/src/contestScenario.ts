/** Local counterfactuals only. No changes to confirmed memories or uploaded rules. */
export type Fact = "ok" | "no" | "unknown";
type Status = Fact | "blocked";
type Check = {state: Fact; label: string; field?: "year" | "team"; years?: number[];
  low?: number; high?: number; rule?: string};
type Mode = "online_only" | "onsite_only";
type Time = "weekend_only" | "weekday_only";
export type Preference = {venue?: Mode; timing?: Time};
export type Sample = Preference & {year?: number | null; team?: number | null};
export type Card = {id: string; title: string; due: string; state: Fact; checks: Check[];
  sources: string[]; conflict: boolean; venue: Mode | "both" | "unknown"; timing: Time | "both" | "unknown"};
export const verdict = { ok: "已核条件相符", no: "不符合", unknown: "待核实", blocked: "偏好不符" };
export const modes = {online_only: "线上", onsite_only: "线下", weekend_only: "周末", weekday_only: "工作日"};

function checkRule(rule: Check, sample: Sample): Check {
  const field = rule.field;
  if (!field) return rule; // A withdrawn credential, closed date or unknown evidence cannot be waived.
  const value = sample[field];
  if (!value) return { ...rule, state: "unknown", label: field === "year" ? "请补充年级" : "请补充队伍人数" };
  const pass = field === "year" ? rule.years?.includes(value)
    : rule.low !== undefined && rule.high !== undefined && value >= rule.low && value <= rule.high;
  const actual = field === "year" ? "大" + "一二三四五"[value - 1] : value + " 人";
  return { ...rule, state: pass ? "ok" : "no", label: pass ? actual + (field === "year" ? "年级相符" : "组队相符")
    : actual + " · " + rule.rule };
}

function match(card: Card, sample: Sample) {
  const checks = card.checks.map(rule => checkRule(rule, sample));
  const hard = checks.some(x => x.state === "no");
  let blocked = false;
  for (const key of ["venue", "timing"] as const) {
    const filter = sample[key];
    if (!filter) continue;
    const actual = card[key];
    if (actual === "unknown") checks.push({state: "unknown", label: key === "venue" ? "形式未知" : "时间未知"});
    else if (actual !== "both" && actual !== filter) {
      blocked = true;
      checks.push({state: "no", label: "只看" + modes[filter] + "，公告为" + modes[actual]});
    }
  }
  const state: Status = hard ? "no" : blocked ? "blocked" : checks.some(c => c.state === "unknown") ? "unknown" : "ok";
  return {checks, state};
}

export function scenario(cards: Card[], base: Sample, next: Sample) {
  const keys = (["venue", "timing", "year", "team"] as const).filter(k => (base[k] || null) !== (next[k] || null));
  const changed = keys.length > 0;
  const priority = {ok: 0, unknown: 1, blocked: 2, no: 3};
  const rows = cards.map(card => {
    const current = match(card, next), before = match(card, base);
    const affected = before.state !== current.state;
    const reasons: string[] = [];
    if (changed) {
      for (const key of keys) {
        if (key === "year" || key === "team") {
          const rule = card.checks.find(c => c.field === key)?.rule;
          if (rule) reasons.push(rule);
        } else if (card[key] === "unknown") {
          reasons.push(key === "venue" ? "公告没写参与形式" : "公告没写时段");
        } else if (card[key] !== "both") {
          reasons.push("公告为" + modes[card[key]]);
        }
      }
    }
    const explanation = affected ? verdict[before.state] + " → " + verdict[current.state] +
      (reasons.length ? "，" + reasons.join("、") : "") : "";
    return {...card, ...current, affected, explanation};
  }).sort((a, b) => priority[a.state] - priority[b.state] || Number(b.affected) - Number(a.affected));
  return { rows, changed, affected: rows.filter(row => row.affected).length };
}
