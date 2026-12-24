import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { App, Button, Select } from "antd";
import { BellOutlined, ArrowRightOutlined, CalendarOutlined, CheckOutlined, ClockCircleOutlined, ExportOutlined,
  FileTextOutlined, GlobalOutlined, ReadOutlined, ScheduleOutlined } from "@ant-design/icons";
import { request } from "./api";
import type { Library } from "./store";
import { dailyPath } from "./daily";
import type { BriefItem, useDaily } from "./daily";
import "./today.css";

const Agenda = lazy(() => import("./Agenda"));
const PageWatch = lazy(() => import("./PageWatch"));
export type TodayView = "today" | "agenda" | "watch";
type Daily = ReturnType<typeof useDaily>;
type Props = {
  selectedSlot?: import("./Agenda").SelectedSlot; onSlotHandled: () => void;
  library: Library; libraries: Library[]; daily: Daily; view: TodayView;
  onView: (library: string, view: TodayView) => void; onSource: (item: BriefItem) => void;
  onDone: (id: string) => Promise<void>; onMemory: (id: string) => void;
  onKnowledge: (school?: boolean) => void; onChanged: () => void;
};
type Campus = {
  items: { url: string; title: string; excerpt: string }[]; notice: string;
  omitted: { url: string; title: string; reason: string; memoryId: string }[];
};

function useOnDemand<T>() {
  const controller = useRef<AbortController | null>(null);
  const [value, setValue] = useState<T>();
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  useEffect(() => () => controller.current?.abort(), []);
  function clear() {
    controller.current?.abort();
    setValue(undefined);
    setLoading(false);
    setError("");
  }
  async function ask(url: string, topic?: string) {
    clear();
    const active = new AbortController();
    controller.current = active;
    setLoading(true);
    try {
      const result = await request<T>(url, {method: "POST", body: JSON.stringify({enabled: true, topic}), signal: active.signal});
      if (!active.signal.aborted) setValue(result);
    } catch (e) {
      if (!active.signal.aborted) setError(e instanceof Error ? e.message : "暂时无法请求，请稍后重试。");
    } finally {
      if (!active.signal.aborted) setLoading(false);
    }
  }
  return {ask, value, clear, loading, error};
}

function SchoolNews({library, daily, onMemory, onKnowledge}: Pick<Props,"library"|"daily"|"onMemory"|"onKnowledge">) {
  const school = daily.brief?.school;
  const [topic, setTopic] = useState("竞赛");
  const news = useOnDemand<Campus>();
  return <section className="daily-campus">
    <h2><GlobalOutlined /> 校园公告</h2>
    {school ? <>
      <button className="daily-link school-link" onClick={() => onKnowledge(true)}>{school} <ArrowRightOutlined /></button>
      <div className="daily-query">
        <Select aria-label="校园公告主题" classNames={{ popup: { root: "qiyu-select-menu--sage" } }}
          value={topic} options={["竞赛","奖学金","科研","教务"].map(value => ({value, label: value}))}
          onChange={value => { news.clear(); setTopic(value); }} />
        <Button loading={news.loading} onClick={() => news.ask(dailyPath(library.id) + "/campus", topic)}>查官网</Button>
      </div>
      <p className="daily-fine">联网时只用公开校名或官网域名和主题。</p>
      {news.error && <p className="knowledge-error" role="alert">{news.error}</p>}
      {news.value && <div aria-live="polite">
        {news.value.items.map(item => <details key={item.url}><summary>{item.title}</summary>
          <p>{item.excerpt}</p>
          <a href={item.url} rel="noopener noreferrer" target="_blank">查看官网原文 <ExportOutlined /></a>
        </details>)}
        {news.value.omitted.length > 0 && <details><summary>已按偏好筛去 {news.value.omitted.length} 条</summary>
          {news.value.omitted.map(item => <div key={item.url}>
            <a href={item.url} target="_blank" rel="noopener noreferrer">{item.title}</a>
            <p>{item.reason}</p>
            <button className="daily-link" onClick={() => onMemory(item.memoryId)}>核对偏好</button>
          </div>)}
        </details>}
        <p className="daily-fine" role="status">{news.value.notice}</p>
      </div>}
    </> : <>
      <p>填好学校，就能在这里查竞赛、奖学金和教务通知。</p>
      <button className="daily-link" onClick={() => onKnowledge(true)}>设置学校官网 <ArrowRightOutlined /></button>
    </>}
  </section>;
}

function Advice({library, count}: {library: string; count: number}) {
  const advice = useOnDemand<{text:string}>();
  return <section className="daily-advice">
    <h2>今天，从哪里开始？</h2>
    {advice.value && <p aria-live="polite">{advice.value.text}</p>}
    {advice.error && <p role="alert" className="knowledge-error">{advice.error}</p>}
    <p className="daily-fine">DeepSeek 会收到今天的日期和{count > 8 ? "前 8 条" : "这 " + count + " 条"}待办的标题、类型和说明。</p>
    <Button className="knowledge-main-action" loading={advice.loading}
      onClick={() => advice.ask(dailyPath(library) + "/advice")}>{advice.value ? "换个建议" : "请栖语给个建议"}</Button>
  </section>;
}

const actionLabel = {deadline: "查看原文", followup: "查看原话", tracker: "去打卡", decision: "去复盘", capsule: "打开胶囊", reminder: "已完成"};
function BriefList({onSource, onDone, onKnowledge, items, plan}: Pick<Props,"onSource"|"onDone"|"onKnowledge"> & {
  items: BriefItem[]; plan: (item: BriefItem) => void;
}) {
  const {message} = App.useApp();
  const [saving, setSaving] = useState("");
  async function done(id:string) {
    setSaving(id);
    try { await onDone(id); }
    catch (e) { message.error(e instanceof Error ? e.message : "未能更新提醒"); }
    finally { setSaving(""); }
  }
  return <section className="daily-attention">
    <h2>近期要留意的事</h2>
    {items.length === 0 ? <div className="daily-empty">
      <p>暂时没有到期提醒。把比赛通知存进知识库，栖语会在这里列出未来 30 天的截止日期。</p>
      <button className="daily-link" onClick={() => onKnowledge()}>去个人知识库 <ArrowRightOutlined /></button>
    </div> : <ul>{items.map(item => <li key={item.key}>
      <div className="daily-item">
        <span className={"daily-detail" + (item.kind === "deadline" ? " deadline" : "")}>{item.label}　{item.detail}</span>
        <strong>{item.title}</strong>
      </div>
      <div className="daily-item-controls">
        {item.kind === "reminder" ? <button className="daily-link" disabled={!!saving} onClick={() => done(item.id)}>
          <CheckOutlined /> 标为完成</button> : <button className="daily-link" onClick={() => onSource(item)}>
          {item.kind === "deadline" && <FileTextOutlined />} {actionLabel[item.kind]}</button>}
        {item.kind !== "capsule" && <button className="daily-link" onClick={() => plan(item)}>
          <CalendarOutlined /> 排入日程</button>}
      </div>
    </li>)}</ul>}
  </section>;
}

function TodayLine({daily, open}: {daily: Daily; open: () => void}) {
  return <section className="daily-timeline">
    <div className="daily-section-top"><h2>今天的安排</h2>
      <button className="daily-link" onClick={open}>查看整周 <ArrowRightOutlined /></button>
    </div>
    {daily.today.length ? <ol>{daily.today.map(item => <li key={item.id}
      className={item.done ? "done" : item.start <= daily.now && daily.now < item.end ? "live" : ""}>
      <time dateTime={item.start}>{item.start.slice(11)} – {item.end.slice(11)}</time>
      <span>{item.title}</span>
      {item.done ? <small><CheckOutlined /> 已完成</small> :
        item.start <= daily.now && daily.now < item.end && <small>进行中</small>}
    </li>)}</ol> : <div className="daily-empty">
      <p>今天还没有安排。先记下上课或开会的时间，栖语就能帮你找出空档。</p>
      <button className="daily-link" onClick={open}><ClockCircleOutlined /> 去安排时间</button>
    </div>}
  </section>;
}

export default function Today(props: Props) {
  const {library, libraries, onView, view, daily} = props;
  const {brief} = daily;
  const [draft, setDraft] = useState<BriefItem>();
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => heading.current?.focus({preventScroll:true}), []);
  const day = new Date((brief?.day ?? daily.now.slice(0,10)) + "T12:00:00+08:00");
  const dateText = new Intl.DateTimeFormat("zh-CN", {month:"long", day:"numeric", timeZone:"Asia/Shanghai"}).format(day);
  const weekday = new Intl.DateTimeFormat("zh-CN", {weekday:"long", timeZone:"Asia/Shanghai"}).format(day);
  const open = () => onView(library.id, "agenda");
  const changes = brief?.watches?.filter(item => item.unread) ?? [];
  const failed = brief?.watches?.filter(item => item.error) ?? [];
  const seeChanges = () => onView(library.id, "watch");
  return <div className={"knowledge-page today-page" + (view !== "today" ? " notebook-compact" : "")}>
    <header className="knowledge-page-header daily-header">
      <h1 tabIndex={-1} ref={heading}>{dateText}<small>{weekday}</small></h1>
      <label className="knowledge-library-choice"><span>所属记忆库</span>
        <Select aria-label="所属记忆库" value={library.id} onChange={id => onView(id, view)}
          options={libraries.map(item => ({label: item.name, value: item.id}))} />
      </label>
    </header>
    <div className="notebook-tabs" role="group" aria-label="今日视图">
      <button aria-pressed={view === "today"} onClick={() => view !== "today" && onView(library.id, "today")}><ReadOutlined /> 今日简报</button>
      <button aria-pressed={view === "agenda"} onClick={() => view !== "agenda" && open()}><ScheduleOutlined /> 智能日程</button>
      <button aria-pressed={view === "watch"} onClick={() => view !== "watch" && seeChanges()}>
        <BellOutlined /> 网页关注{changes.length > 0 && <span className="watch-count">{changes.length}</span>}
      </button>
    </div>
    {view === "watch" && daily.ready ? <Suspense fallback={<p role="status">正在打开网页关注…</p>}>
      <PageWatch library={library.id} watches={brief?.watches} onChanged={() => { daily.retry(); props.onChanged(); }} />
    </Suspense> : view === "agenda" && daily.ready ? <Suspense fallback={<p role="status">正在打开日程…</p>}>
      <Agenda key={library.id} library={library.id}
        draft={props.selectedSlot ? { ...props.selectedSlot, slot: props.selectedSlot } : draft}
        onDraftHandled={() => { setDraft(undefined); props.onSlotHandled(); }} onChange={props.onChanged} />
    </Suspense> : daily.error ? <div className="knowledge-load-error" role="alert">
      <p>{daily.error}</p><Button onClick={daily.retry}>重试</Button></div> :
      !brief ? <p role="status" className="knowledge-empty">正在整理今天的安排…</p> :
      <div className="daily-journal">
        <div className="daily-sheet">
          <TodayLine daily={daily} open={open} />
          {(changes.length > 0 || failed.length > 0) && <section className="daily-attention">
            <h2>{changes.length ? "关注的网页有更新" : "网页检查未完成"}</h2>
            {!!changes.length && <button className="daily-link" onClick={seeChanges}>
              {changes[0].title}{changes.length > 1 && " 等 " + changes.length + " 个网页"} <ArrowRightOutlined />
            </button>}
            {!!failed.length && <div><button className="daily-link" onClick={seeChanges}>
              {failed.length} 个网页未能读取，查看原因 <ArrowRightOutlined />
            </button></div>}
          </section>}
          <BriefList {...props} items={brief.items} plan={item => {
            const action = item.kind === "deadline" ? item.label.replace(/截止$/, "") : "";
            setDraft(action && !item.title.endsWith(action) ? {...item, title: action + " · " + item.title} : item);
            open();
          }} />
        </div>
        <aside className="daily-aside" aria-label="简报工具">
          {!!brief.items.length && <Advice key={JSON.stringify(brief.items.slice(0,8))} library={library.id} count={brief.items.length} />}
          <SchoolNews key={brief.school} {...props} />
        </aside>
      </div>}
  </div>;
}
