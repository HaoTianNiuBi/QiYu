import { useEffect, useRef, useState } from "react";
import { Button, Checkbox, Input, InputNumber, Modal, Select } from "antd";
import { ArrowRightOutlined, CheckOutlined, ClockCircleOutlined, CompassOutlined, LoadingOutlined } from "@ant-design/icons";
import { planningRequest, streamAssistant } from "./api";
import type { Library } from "./store";
import type { ChatPlan, PlanCalendar, PlanSlot } from "./api";
import { scenario, verdict } from "./contestScenario";
import type { Card, Preference, Sample } from "./contestScenario";
import "./contest.css";

const actions = { plan: "选择工具", notices: "查通知", certificates: "查证书", official: "查官网",
  eligibility: "核资格", schedule: "找空档" };
type Step = { type: "step"; tool: keyof typeof actions; origin: "model" | "local" | "dependency";
  state: "running" | "done" | "fallback"; count?: number };
type Result = {
  mode: "local" | "model"; modelNote: string; version: string;
  sources: {id: string; title: string; version: number; kind: "notice" | "award"; quote: string}[];
  web: {url: string; title: string; label: string; content: string}[];
  webNote: string; cards: Card[]; input: Sample; preferences: Preference;
  calendar: PlanCalendar | null; suggested: Sample;
};
type Props = {library: Library; initial: string; configured: boolean; online: boolean;
  resume?: ChatPlan; confirm?: boolean;
  onClose: () => void; onFile: (id: string) => void;
  onAgenda: (slot: PlanSlot | undefined, title: string, version: string) => void};
const prompt = "根据通知和证书核对我能报哪些比赛，找一小时准备。";
const grades = ["大一", "大二", "大三", "大四", "大五"].map((label, i) => ({ label, value: i + 1 }));

function Steps({steps, busy}: {steps: Step[]; busy: boolean}) {
  const latest = steps[steps.length - 1];
  if (!latest) return null;
  return <details className="contest-steps">
    <summary><span role="status">{busy ? <><LoadingOutlined /> {actions[latest.tool]}中…</> :
      <>执行记录 · {steps.filter(s => s.tool !== "plan").length} 项</>}</span></summary>
    <ol>{steps.map((s, index) =>
      <li key={index}><span>{s.state === "running" ? <LoadingOutlined /> :
        s.state === "fallback" ? "↳" : <CheckOutlined />} {actions[s.tool]}</span>
        <span>{s.origin === "model" ? "DeepSeek" : s.origin === "dependency" ? "配套检查" : "本地"}
          {s.count !== undefined ? " · " + s.count + " 项" : ""}</span></li>)}</ol>
  </details>;
}

const venueOptions = [{value: "", label: "不限形式"}, {value: "online_only", label: "只看线上"},
  {value: "onsite_only", label: "只看线下"}];
const timingOptions = [{value: "", label: "不限时段"}, {value: "weekend_only", label: "只看周末"},
  {value: "weekday_only", label: "只看工作日"}];

function Review({result, onFile, onAgenda, sample, change}: Pick<Props, "onFile" | "onAgenda"> & {
  result: Result; sample: Sample; change: (s: Sample) => void;
}) {
  const {cards, sources, web, calendar} = result;
  const base = {...result.preferences, ...result.input};
  const view = scenario(cards, base, sample);
  const slotsInvalid = view.rows.some(c => c.affected && (c.state !== "ok" || cards.find(b => b.id === c.id)?.state === "no"));
  return <div className="contest-results">
    {result.modelNote && <p>{result.modelNote}</p>}
    {!!cards.length && <div className="contest-whatif">
      <div className="contest-filters">
        <Select<Preference["venue"] | ""> size="small" aria-label="临时参与形式" value={sample.venue ?? ""} options={venueOptions}
          onChange={venue => change({...sample, venue: venue || undefined})} />
        <Select<Preference["timing"] | ""> size="small" aria-label="临时参与时段" value={sample.timing ?? ""} options={timingOptions}
          onChange={timing => change({...sample, timing: timing || undefined})} />
        {view.changed ? <button type="button" onClick={() => change(base)}>还原</button> : <small>仅本次</small>}
      </div>
      {view.changed && <div className="contest-delta" role="status">
        {view.affected ? view.affected + " 项结果变化" : "结果未变，其他条件仍适用"}
      </div>}
    </div>}
    {view.rows.map(card => <article key={card.id} data-state={card.state}>
      <h4>{card.title} <span>{verdict[card.state]}</span></h4>
      {card.explanation && <p className="contest-explain">{card.explanation}</p>}
      {card.due && <p>报名截止 {card.due}</p>}
      <ul className="contest-checks">{card.checks.map(({state, label, field}, i) =>
        <li key={i} data-state={state}>{state === "ok" && <CheckOutlined />} {field && result.suggested[field]
          ? field === "year" ? "年级待确认" : "人数待确认" : label}</li>)}</ul>
    </article>)}
    {!cards.length && !web.length && !sources.length && !calendar && !result.webNote &&
      <p>这次没找到对应资料。请核对比赛名称或先上传通知。</p>}
    {calendar && <section>
      <h4><span><ClockCircleOutlined /> 空档{calendar.duration > 0 && calendar.duration <= 840 ? ` · ${calendar.duration} 分钟` : ""}</span>
        {calendar.slots.length <= 1 && !slotsInvalid && <button type="button" aria-label="查看日程"
          onClick={() => onAgenda(calendar.slots[0], calendar.title, result.version)}>
          查看日程 <ArrowRightOutlined /></button>}</h4>
      {slotsInvalid ? <p>条件已变，请重新核对空档。</p> : calendar.note ? <p>{calendar.note}</p> :
        <><ul className="contest-slots">{calendar.slots.map(s =>
          <li key={s.start}><button type="button" onClick={() => onAgenda(s, calendar.title, result.version)}>
            {s.start.slice(5).replace("T", " ")}–{s.end.slice(11)}
            {calendar.slots.length > 1 && <ArrowRightOutlined />}</button></li>)}</ul>
          <small>北京时间 · 仅预览，未保存</small></>}
    </section>}
    {result.webNote && <p>{result.webNote}</p>}
    {!!web.length && <section>
      <h4>官网线索</h4>
      {web.map(s => <details key={s.url}><summary><small>{s.label}</small> {s.title}</summary>
        <blockquote>{s.content}</blockquote>
        <a href={s.url} rel="noreferrer noopener" target="_blank">打开官网 ↗</a></details>)}
    </section>}
    {!!sources.length && <section>
      <h4>本库依据 · {sources.length}</h4>
      {sources.map(s => <details key={s.id}>
        <summary>{s.title} <small>v{s.version}</small></summary>
        <blockquote>{s.quote}</blockquote>
        <button type="button" aria-label="查看原件" onClick={() => onFile(s.id)}>查看原件 <ArrowRightOutlined /></button>
      </details>)}
    </section>}
  </div>;
}

export default function ContestAssistant(props: Props) {
  const { library, initial, configured, onClose } = props;
  const [text, setText] = useState(initial.trim() || prompt);
  const prior = props.resume;
  const [year, setYear] = useState<number | undefined>(prior?.input.year ?? prior?.suggested.year ?? undefined);
  const [team, setTeam] = useState<number | null>(prior?.input.team ?? prior?.suggested.team ?? null);
  const [revision, setRevision] = useState(prior?.version);
  const [pending, setPending] = useState(Boolean(prior?.suggested.year || prior?.suggested.team));
  const [preferences, setPreferences] = useState<Preference>({});
  const [online, setOnline] = useState(configured && props.online);
  const [model, setModel] = useState(configured && !prior);
  const [busy, setBusy] = useState(false);
  const [steps, setSteps] = useState<Step[]>([]);
  const [error, setError] = useState("");
  const [result, setResult] = useState<Result>();
  const [checking, setChecking] = useState(false);
  const inferred = useRef({year: Boolean(year), team: Boolean(team)});
  const current = useRef<AbortController | null>(null);
  const area = useRef<HTMLDivElement>(null);

  useEffect(() => {
    // A click on “按此核对” is a one-time confirmation. Editing opens the same form idle.
    const run = props.confirm && prior ? requestAnimationFrame(() => void start()) : undefined;
    return () => {
      if (run !== undefined) cancelAnimationFrame(run);
      current.current?.abort();
    };
  }, []);
  function discardInputs() {
    if (inferred.current.year) setYear(undefined);
    if (inferred.current.team) setTeam(null);
    inferred.current = {year: false, team: false};
    setRevision(undefined);
    setPending(false);
  }
  useEffect(() => {
    if (!revision || busy) return;
    let stale = false;
    let running = false;
    const check = async () => {
      if (document.hidden) { setChecking(true); return; }
      if (running) return;
      running = true;
      try {
        const {version} = await planningRequest<{version: string}>(library.id, "assistant/version");
        if (version !== revision) throw Error();
        if (!stale) setChecking(false);
      } catch {
        if (!stale) {
          discardInputs();
          setError("资料可能已变化，请重新核对。");
          setResult(undefined);
          setSteps([]);
        }
      } finally { running = false; }
    };
    window.addEventListener("focus", check);
    window.addEventListener("storage", check);
    document.addEventListener("visibilitychange", check);
    const poll = window.setInterval(check, 5000);
    return () => {
      stale = true;
      window.removeEventListener("focus", check);
      window.removeEventListener("storage", check);
      document.removeEventListener("visibilitychange", check);
      window.clearInterval(poll);
    };
  }, [library.id, revision, busy]);

  function clear() {
    current.current?.abort();
    setError("");
    setResult(undefined);
    setChecking(false);
    setSteps([]);
    setBusy(false);
  }

  async function start() {
    if (busy || !text.trim() || text.length > 500) return;
    clear();
    const controller = new AbortController();
    current.current = controller;
    setBusy(true);
    try {
      const output = await streamAssistant<Result, Step>(library,
        {question: text.trim(), online, model, year, team, revision}, controller.signal, event => {
          if (!controller.signal.aborted) setSteps(previous => {
            const last = previous[previous.length - 1];
            return last?.tool === event.tool && last.state === "running"
              ? [...previous.slice(0, -1), event] : [...previous, event];
          });
        });
      if (!controller.signal.aborted) {
        const nextYear = output.input.year ?? output.suggested.year;
        const nextTeam = output.input.team ?? output.suggested.team;
        if (!year && nextYear) { inferred.current.year = true; setYear(nextYear); }
        if (!team && nextTeam) { inferred.current.team = true; setTeam(nextTeam); }
        setPending(Boolean(output.suggested.year || output.suggested.team));
        setRevision(output.version);
        setPreferences(output.preferences);
        setResult(output);
        requestAnimationFrame(() => area.current?.scrollIntoView({block: "nearest"}));
      }
    } catch (e) {
      if (!controller.signal.aborted) {
        setSteps([]);
        if (revision) discardInputs();
        setError(e instanceof Error ? e.message : "暂时无法核对，请重试。");
      }
    } finally { if (!controller.signal.aborted) setBusy(false); }
  }

  return <Modal open centered width={570} footer={null} rootClassName="contest-dialog"
    onCancel={onClose} title={<><CompassOutlined /> 竞赛助手 <small>{library.name}</small></>}>
    <div className="contest-form">
      <Input.TextArea aria-label="竞赛问题" placeholder={prompt} value={text} disabled={busy}
        autoSize={{ minRows: 2, maxRows: 4 }} onChange={e => {
          clear();
          discardInputs();
          setText(e.target.value);
        }} />
      <div className="contest-fields">
        <Select aria-label="我的年级" disabled={busy} value={year} allowClear placeholder="年级"
          onChange={v => { if (!result?.cards.length) { clear(); inferred.current.year = false; } setYear(v); }} options={grades} />
        <InputNumber aria-label="队伍人数" inputMode="numeric" disabled={busy} value={team}
          min={1} max={100} precision={0} placeholder="队伍人数" onChange={v => { if (!result?.cards.length) { clear(); inferred.current.team = false; } setTeam(v); }} />
        <Button type={busy ? "default" : "primary"} disabled={!busy && (!text.trim() || text.length > 500)}
          onClick={busy ? clear : start}>{busy ? "停止" : pending ? "确认并核对" : result ? "重新核对" : "开始核对"}</Button>
      </div>
      {pending && !busy && <small role="status">已带入上次提到的条件，可修改，仅用于本次核对。</small>}
      {configured && <div className="contest-mode">
        <Checkbox disabled={busy} checked={model} onChange={e => { clear(); setModel(e.target.checked); }}>AI 选工具</Checkbox>
        <Checkbox disabled={busy} checked={online} onChange={e => { clear(); setOnline(e.target.checked); }}>查官网</Checkbox>
        {model && <small>仅向模型发送问题和结果数量</small>}
      </div>}
      {text.length > 500 && <p role="alert">请把问题缩短到 500 字以内。</p>}
      {error && <p role="alert">{error}</p>}
    </div>
    <div ref={area}>
      <Steps steps={steps} busy={busy} />
      {result && !checking && <Review result={result} onFile={props.onFile} onAgenda={props.onAgenda}
        sample={{...preferences, ...(pending ? result.input : {year, team})}} change={s => {
          setPreferences({venue: s.venue, timing: s.timing});
          if (!pending) {
            setYear(s.year ?? undefined);
            setTeam(s.team ?? null);
          }
        }} />}
    </div>
  </Modal>;
}
