// All measurements and grading stay in this tab. A record represents a run, not a verified identity.
export type CaseId = "bamboo" | "creek";
type Mode = "manual" | "assisted";
export type Group = "practice" | "volunteer";
export type Round = { sample: CaseId; mode: Mode; answers: string[]; elapsedMs: number; interrupted: boolean };
export type Trial = { protocol: "qiyu-pair-1"; id: string; group: Group; rounds: Round[] };
export const fields = ["报名截止", "作品提交截止", "最多几人"];
export const method = {manual: "自己查", assisted: "栖语辅助"};
export const options = {
  bamboo: [["4月8日", "4月10日", "4月12日"], ["4月12日", "4月18日", "4月22日"], ["3人", "4人", "5人"]],
  creek: [["5月9日", "5月11日", "5月13日"], ["5月13日", "5月19日", "5月23日"], ["2人", "3人", "4人"]],
};
// Predetermined reference answers; do not grade participants against generated hints.
export const key = {bamboo: ["4月12日", "4月18日", "3人"], creek: ["5月13日", "5月19日", "4人"]};

export function assignment(draw: number): Pick<Round, "mode" | "sample">[] {
  return [0, 1].map(i => ({
    sample: (draw & 1) === i ? "bamboo" : "creek",
    mode: ((draw >> 1) & 1) === i ? "manual" : "assisted",
  }));
}

export function shuffled(items: string[]) {
  const result = [...items];
  for (let i = result.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [result[i], result[j]] = [result[j], result[i]];
  }
  return result;
}

export function correct(r: Round) {
  return r.answers.filter((v, i) => v === key[r.sample][i]).length;
}

function record(value: unknown, names: string[]): value is Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  return Object.keys(value).length === names.length && names.every(k => Object.hasOwn(value, k));
}
function validRound(r: unknown): r is Round {
  if (!record(r, ["sample", "mode", "answers", "elapsedMs", "interrupted"])) return false;
  const { sample, mode, answers, elapsedMs } = r;
  return (sample === "bamboo" || sample === "creek") && (mode === "manual" || mode === "assisted") &&
    typeof r.interrupted === "boolean" && typeof elapsedMs === "number" && Number.isSafeInteger(elapsedMs) &&
    elapsedMs > 0 && elapsedMs <= 86_400_000 && Array.isArray(answers) && answers.length === 3 &&
    answers.every((v, i) => typeof v === "string" && options[sample][i].includes(v));
}

export function readTrial(value: unknown): Trial | null {
  if (!record(value, ["protocol", "id", "group", "rounds"]) || value.protocol !== "qiyu-pair-1"
    || typeof value.id !== "string" || !/^[a-f0-9]{32}$/.test(value.id)
    || (value.group !== "volunteer" && value.group !== "practice") || !Array.isArray(value.rounds)) return null;
  const [a, b] = value.rounds;
  if (value.rounds.length !== 2 || !validRound(a) || !validRound(b)
    || a.mode === b.mode || a.sample === b.sample) return null;
  return { protocol: value.protocol, id: value.id, group: value.group, rounds: [a, b] };
}

function median(ns: number[]) {
  const n = ns.length;
  if (!n) return null;
  ns.sort((a, b) => a - b);
  return (ns[Math.floor((n - 1) / 2)] + ns[Math.floor(n / 2)]) / 2;
}

export function summarize(inputs: unknown[]) {
  const seen = new Map<string, Trial>();
  const conflicts = new Set<string>();
  let invalid = 0, duplicate = 0, practice = 0, interrupted = 0;
  for (const data of inputs) {
    const t = readTrial(data);
    if (!t) { invalid++; continue; }
    const prior = seen.get(t.id);
    if (prior) {
      const fingerprint = (v: Trial) => JSON.stringify([v.group, v.rounds.map(
        r => [r.sample, r.mode, r.answers, r.elapsedMs, r.interrupted])]);
      if (fingerprint(prior) !== fingerprint(t)) conflicts.add(t.id);
      else duplicate++;
    } else seen.set(t.id, t);
  }
  const active = [...seen.values()].filter(t => {
    if (conflicts.has(t.id)) return false;
    if (t.group === "practice") { practice++; return false; }
    if (t.rounds.some(r => r.interrupted)) { interrupted++; return false; }
    return true;
  });
  const count = active.length;
  function stats(mode: Mode) {
    const rounds = active.map(t => t.rounds.find(r => r.mode === mode)!);
    const score = rounds.reduce((sum, r) => sum + correct(r), 0);
    return {score, accuracy: count ? score / (count * 3) : null, all: rounds.filter(r => correct(r) === 3).length,
      medianMs: median(rounds.map(r => r.elapsedMs)),
      byField: fields.map((_, i) => rounds.filter(r => r.answers[i] === key[r.sample][i]).length)};
  }
  const manual = stats("manual"), assisted = stats("assisted");
  const deltas = active.map(t => t.rounds.find(r => r.mode === "manual")!.elapsedMs -
    t.rounds.find(r => r.mode === "assisted")!.elapsedMs);
  return {count, invalid, duplicate, conflicts: conflicts.size, practice, interrupted, manual, assisted,
    firstManual: active.filter(t => t.rounds[0].mode === "manual").length,
    firstBamboo: active.filter(t => t.rounds[0].sample === "bamboo").length,
    medianSavedMs: median(deltas), gain: count ? (assisted.score - manual.score) / (count * 3) : null};
}

export function csv(stats: ReturnType<typeof summarize>) {
  const rows = [
    ["方式", "有效配对记录", "正确数", "字段数", "正确率(%)", "全对记录", "用时中位数(秒)", ...fields.map(t => t + "正确数")],
    ...(["manual", "assisted"] as const).map(mode => {
      const s = stats[mode];
      return [method[mode], stats.count, s.score, 3 * stats.count,
        s.accuracy == null ? "" : (100 * s.accuracy).toFixed(2), s.all,
        s.medianMs == null ? "" : (s.medianMs / 1000).toFixed(2), ...s.byField];
    }),
    ["配对节省时间中位数(秒)", stats.medianSavedMs == null ? "" : (stats.medianSavedMs / 1000).toFixed(2)],
    ["正确率变化(百分点)", stats.gain == null ? "" : (stats.gain * 100).toFixed(2)],
    ["先手动查", stats.firstManual], ["先青篁杯", stats.firstBamboo],
    ["自测记录", stats.practice], ["中断记录", stats.interrupted], ["重复文件", stats.duplicate],
    ["冲突编号", stats.conflicts], ["格式无效", stats.invalid],
  ];
  return "\ufeff" + rows.map(row => row.join(",")).join("\r\n");
}
