import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Button, Checkbox, Segmented } from "antd";
import { ArrowRightOutlined, CheckOutlined, DownloadOutlined, PaperClipOutlined } from "@ant-design/icons";
import { request } from "./api";
import { assignment, correct, csv, fields, key, method, options, shuffled, summarize } from "./trialRecords";
import type { CaseId, Group, Round, Trial } from "./trialRecords";
import "./trial.css";

type Sample = {case: CaseId; event: string; documents: {title: string; note: string}[];
  hints: {label: string; value: string; document: number; revised: boolean}[]};
type Task = {mode: Round["mode"]; sample: Sample};
const seconds = (n: number) => (n / 1000).toFixed(1) + " 秒";
const percentage = (n: number) => (100 * n).toFixed(1) + "%";

function download(name: string, data: string, type: string) {
  const url = URL.createObjectURL(new Blob([data], {type}));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 10000);
}

function Summary() {
  const input = useRef<HTMLInputElement>(null);
  const [stats, setStats] = useState<ReturnType<typeof summarize>>();
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  async function collect(files: File[]) {
    setStats(undefined);
    if (!files.length || files.length > 500) { setNote("每次请选择 1 至 500 个 JSON 文件。"); return; }
    setNote("");
    setBusy(true);
    const values: unknown[] = [];
    for (const file of files) {
      if (file.size > 4096 || !file.name.toLowerCase().endsWith(".json")) { values.push(null); continue; }
      try { values.push(JSON.parse(await file.text())); }
      catch { values.push(null); }
    }
    setStats(summarize(values));
    setBusy(false);
  }
  return <details className="trial-import">
    <summary>汇总试用记录</summary>
    <p>一次选齐匿名 JSON 文件。仅在本页统计，每次选择会替换上次结果。</p>
    <input ref={input} aria-label="选择匿名记录" type="file" multiple accept=".json" hidden onChange={event => {
      const batch = Array.from(event.currentTarget.files ?? []);
      event.currentTarget.value = "";
      void collect(batch);
    }} />
    <Button onClick={() => input.current?.click()} loading={busy} icon={<PaperClipOutlined />}>选择记录</Button>
    {note && <p role="alert">{note}</p>}
    {stats && <div aria-live="polite">
      <p>有效配对 {stats.count} 份 · 自测 {stats.practice} · 中断 {stats.interrupted} · 重复 {stats.duplicate}
        {" · "}冲突 {stats.conflicts} · 无效 {stats.invalid}</p>
      {!!stats.count && <>
        <table><thead><tr><th>方式</th><th>正确率</th><th>全对</th><th>用时中位数</th></tr></thead>
          <tbody>{(["manual", "assisted"] as const).map(m => <tr key={m}>
            <th>{method[m]}</th><td>{percentage(stats[m].accuracy!)}</td>
            <td>{stats[m].all} / {stats.count}</td><td>{seconds(stats[m].medianMs!)}</td>
          </tr>)}</tbody></table>
        <p>正确率变化 {(100 * stats.gain!).toFixed(1)} 个百分点，配对节省时间中位数 {seconds(stats.medianSavedMs!)}。</p>
        <p>按匿名记录去重，未核验个人身份。结果仅描述本批试用。</p>
        <Button icon={<DownloadOutlined />} onClick={() => download("栖语-试用对照汇总.csv", csv(stats), "text/csv")}>
          下载统计表</Button>
      </>}
    </div>}
  </details>;
}

function Exercise({task, step, submit, stop}: {task: Task; step: number; submit: (round: Round) => void; stop: () => void}) {
  const {sample, mode} = task;
  const [answers, setAnswers] = useState(["", "", ""]);
  const [choices] = useState(() => options[sample.case].map(shuffled));
  const [source, setSource] = useState<number>();
  const [paused, setPaused] = useState(false);
  const start = useRef(0);
  const interrupted = useRef(false);
  const sent = useRef(false);
  const heading = useRef<HTMLHeadingElement>(null);
  useLayoutEffect(() => {
    start.current = performance.now();
    heading.current?.focus({preventScroll: true});
    window.scrollTo({top: 0});
    const mark = () => {
      if (document.hidden) { interrupted.current = true; setPaused(true); }
    };
    mark();
    document.addEventListener("visibilitychange", mark);
    return () => document.removeEventListener("visibilitychange", mark);
  }, []);
  function finish() {
    if (sent.current || !answers.every(Boolean)) return;
    sent.current = true;
    submit({sample: sample.case, mode, answers, interrupted: interrupted.current,
      elapsedMs: Math.max(1, Math.round(performance.now() - start.current))});
  }
  return <section className="trial-exercise">
    <div className="trial-label"><span>第 {step} / 2 轮 · {method[mode]}</span>
      <span role="status">{paused ? "已中断，仅供自测" : "计时中"}</span></div>
    <h1 ref={heading} tabIndex={-1}>{sample.event}</h1>
    <div className="trial-layout">
      <section aria-label="虚构通知">
        {mode === "assisted" && <aside className="trial-hints">
          <h2>栖语核对</h2>
          {sample.hints.map(h => <button key={h.label} type="button"
            aria-pressed={source === h.document} onClick={() => {
              setSource(h.document);
              document.getElementById("note-" + h.document)?.scrollIntoView({block: "nearest"});
            }}>
            <span>{h.label}</span><strong>{h.value}</strong>
            <span>{h.revised ? "更正" : "依据"} {h.document + 1}</span>
          </button>)}
          {!sample.hints.length && <p>缺少依据，请对照通知。</p>}
        </aside>}
        {sample.documents.map((doc, i) =>
          <article key={doc.title} id={"note-" + i} className={source === i ? "trial-selected" : ""}>
            <h3><span>0{i+1}</span> {doc.title}</h3>
            <p>{doc.note}</p>
          </article>)}
      </section>
      <section aria-label="选择答案">
        {fields.map((label, i) => <fieldset key={label}><legend>{label}</legend>
          <div className="trial-options">{choices[i].map(choice =>
            <label key={choice}>
              <input type="radio" value={choice} name={"item" + i} checked={answers[i] === choice}
                onChange={() => setAnswers(old => old.map((a, j) => i === j ? choice : a))} />
              <span>{choice}</span>
            </label>)}
          </div></fieldset>)}
        <div className="trial-actions">
          <Button type="primary" disabled={!answers.every(Boolean)} onClick={finish}>完成本轮 <ArrowRightOutlined /></Button>
          <Button type="text" onClick={stop}>退出试用</Button>
        </div>
      </section>
    </div>
  </section>;
}

function Report({data, exit}: {data: Trial; exit: () => void}) {
  const trial = data.group === "volunteer" && !data.rounds.some(r => r.interrupted);
  return <section className="trial-report">
    <div className="trial-label">{trial ? "学生自愿试用" : "仅自测 · 不纳入试用统计"}</div>
    <h1>两轮结果</h1>
    <p>每轮 3 项。单次结果只代表本次操作。</p>
    {data.rounds.map(round => <details key={round.sample}>
      <summary>{method[round.mode]} · {correct(round)} / 3 项正确 · {seconds(round.elapsedMs)}</summary>
      <ul>{fields.map((label, i) => <li key={i}>
        <span>{label}</span><span>{round.answers[i]}</span>
        {round.answers[i] === key[round.sample][i] ? <CheckOutlined aria-label="正确" /> :
          <strong>应选 {key[round.sample][i]}</strong>}
      </li>)}</ul>
    </details>)}
    <div className="trial-actions">
      <Button type="primary" icon={<DownloadOutlined />} onClick={() =>
        download("qiyu-trial-" + data.id.slice(0, 8) + ".json", JSON.stringify(data), "application/json")}>下载匿名记录</Button>
      <Button onClick={exit}>回到试用页</Button>
    </div>
    <p>记录含随机编号、试用类型、题目顺序、选项、用时和中断状态。下载后请自行保管。</p>
  </section>;
}

export default function StudentTrial() {
  const [group, setGroup] = useState<Group>("practice");
  const [agreed, setAgreed] = useState(false);
  const [tasks, setTasks] = useState<Task[]>([]);
  const [rounds, setRounds] = useState<Round[]>([]);
  const [ready, setReady] = useState(false);
  const [trialId, setTrialId] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), []);
  async function begin() {
    if (busy || (group === "volunteer" && !agreed)) return;
    setBusy(true);
    setError("");
    const run = new AbortController();
    controller.current = run;
    try {
      const samples = await request<Sample[]>("/api/trial/samples", {signal: run.signal, cache: "no-store"});
      if (run.signal.aborted) return;
      const random = crypto.getRandomValues(new Uint8Array(17));
      const order = assignment(random[0]);
      setTrialId(Array.from(random.slice(1), b => b.toString(16).padStart(2, "0")).join(""));
      setTasks(order.map(t => {
        const item = samples.find(s => s.case === t.sample);
        if (!item) throw Error();
        return {mode: t.mode, sample: item};
      }));
      setReady(true);
    } catch {
      if (!run.signal.aborted) setError("试用题目暂时无法加载，请重试。");
    } finally { if (!run.signal.aborted) setBusy(false); }
  }
  function exit() {
    setTasks([]);
    setRounds([]);
    setReady(false);
    setTrialId("");
    setAgreed(false);
    setGroup("practice");
    window.scrollTo({top: 0});
  }
  return <main className="trial-page">
    <header><a href="/"><img alt="" src="/assets/qiyu-logo.webp" />栖语</a><span>试用对照</span></header>
    {!tasks.length ? <>
      <section className="trial-intro">
        <h1>读通知，找准三个条件</h1>
        <p>两轮虚构赛事，一轮自己查，一轮用栖语。顺序随机，分别计时。</p>
        <Segmented<Group> aria-label="试用身份" value={group} disabled={busy}
          options={[{label: "自测", value: "practice"}, {label: "学生试用", value: "volunteer"}]}
          onChange={value => { setGroup(value); setAgreed(false); }} />
        {group === "volunteer" && <div className="trial-consent">
          <Checkbox checked={agreed} disabled={busy} onChange={e => setAgreed(e.target.checked)}>
            我是在校学生，自愿参加。匿名记录可由我下载后交给项目组统计，可随时退出。
          </Checkbox>
        </div>}
        <div className="trial-actions">
          <Button type="primary" loading={busy} disabled={group === "volunteer" && !agreed} onClick={begin}>
            开始第一轮 <ArrowRightOutlined /></Button>
        </div>
        <p>不读个人资料，答案与用时只留在本页。</p>
        {error && <p role="alert">{error}</p>}
      </section>
      <Summary />
    </> : rounds.length === 2 ? <Report data={{protocol:"qiyu-pair-1", id: trialId, group, rounds}} exit={exit} /> :
      ready ? <Exercise key={rounds.length} task={tasks[rounds.length]} step={rounds.length + 1}
        submit={record => { setRounds(list => [...list, record]); setReady(false); window.scrollTo({top: 0}); }} stop={exit} /> :
      <section className="trial-intro"><h1>第一轮已完成</h1>
        <p>下一轮 · {method[tasks[1].mode]}。准备好后再开始计时。</p>
        <div className="trial-actions">
          <Button type="primary" onClick={() => setReady(true)}>开始第二轮 <ArrowRightOutlined /></Button>
          <Button type="text" onClick={exit}>退出试用</Button>
        </div></section>}
  </main>;
}
