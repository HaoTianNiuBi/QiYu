import { useEffect, useRef, useState } from "react";
import { App, Button, DatePicker, Input, InputNumber, Modal, Segmented } from "antd";
import { CalendarOutlined, CheckOutlined, ClockCircleOutlined, DownloadOutlined, LeftOutlined, PlusOutlined, RightOutlined } from "@ant-design/icons";
import dayjs from "dayjs";
import utc from "dayjs/plugin/utc";
import { planningRequest } from "./api";
import { DateField } from "./DateField";
import type { AgendaSource } from "./SourceSchedule";
import { calendarText } from "./calendar";
import "./agenda.css";

type Slot = import("./api").PlanSlot;
export type SelectedSlot = Slot & { title: string; version: string; library: string; key: string };
export type AgendaItem = Slot & { id: string; version: number; done: boolean; title: string; deadline: string | null };
type Draft = { key: string; title: string; slot?: SelectedSlot; deadline?: string; dueDay?: string; time?: string; monthDay?: string; quote?: string; source?: AgendaSource };
type Props = { library: string; draft?: Draft; onDraftHandled: () => void; onChange: () => void };
type Editing = { auto: boolean; day?: string; item?: AgendaItem; draft?: Draft };
const iso = "YYYY-MM-DD";
const days = "一二三四五六日";
// Inputs already use Beijing wall time. Keep calculations independent of the
// browser's time zone and DST without shifting the displayed clock.
dayjs.extend(utc);
const wallTime = (value: string) => dayjs.utc(value);
const clipTitle = (value: string) => Array.from(value).slice(0, 100).join("");
const chinaNow = () => new Date(Date.now() + 8 * 3600_000).toISOString().slice(0, 16);
const datePart = (stamp: string) => stamp.slice(0, 10);
const clock = (stamp: string) => stamp.slice(11, 16);
const shift = (day: string, offset: number) => wallTime(day).add(offset, "day").format(iso);
const timeLabel = (minutes: number) => [minutes >= 60 && Math.floor(minutes / 60) + " 小时",
  minutes % 60 > 0 && minutes % 60 + " 分钟"].filter(Boolean).join(" ");
const errorText = (failure: unknown) => failure instanceof Error ? failure.message : "无法更新日程，请重试。";
const weekLabel = (day: string) => `${wallTime(day).format("M 月 D 日")}　周${days[(wallTime(day).day() + 6) % 7]}`;
const lengthOf = (slot: Slot) => wallTime(slot.end).diff(wallTime(slot.start), "minute");

export function AgendaEditor({ library, editing, close, saved }: {
  library: string; editing: Editing; close: () => void; saved: (start: string) => void;
}) {
  const { item, draft } = editing;
  const now = wallTime(chinaNow());
  const today = now.format(iso);
  const day = editing.day ?? today;
  const source = draft?.source;
  const selected = draft?.slot;
  const firstDay = day < today ? today : day;
  const target = draft?.deadline ?? item?.deadline ?? `${shift(firstDay, 2)}T22:00`;
  const [auto, setAuto] = useState(editing.auto);
  const [title, setTitle] = useState(() => clipTitle(item?.title ?? draft?.title ?? ""));
  const [duration, setDuration] = useState(String(item ? lengthOf(item) : selected ? lengthOf(selected) : 60));
  const nextHalfHour = now.add(30 - now.minute() % 30, "minute");
  const rollToTomorrow = !item && !selected && day === today && nextHalfHour.add(60, "minute").format(iso) !== today;
  const [fixedDay, setFixedDay] = useState(rollToTomorrow ? shift(day, 1) : day);
  const [fixedTime, setFixedTime] = useState(item ? clock(item.start) : selected ? clock(selected.start)
    : day === today && !rollToTomorrow && now.hour() >= 9 ? nextHalfHour.format("HH:mm") : "09:00");
  const [earliest, setEarliest] = useState(firstDay);
  const missingTime = !!(source || draft?.dueDay) && !draft?.deadline && !draft?.time;
  const missingDate = !!source && !draft?.deadline && !draft?.dueDay;
  const [due, setDue] = useState(missingDate ? "" : draft?.deadline ? datePart(target) : draft?.dueDay ?? datePart(target));
  const [dueTime, setDueTime] = useState(missingTime ? "" : draft?.time ?? clock(target));
  const [from, setFrom] = useState("08:00");
  const [until, setUntil] = useState("22:00");
  const [slots, setSlots] = useState<Slot[]>();
  const [choice, select] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const { modal } = App.useApp();
  const proposed = slots?.[choice];
  const minutes = Number(duration);
  const validDuration = /^\d+$/.test(duration) && minutes > 0 && minutes < 1440;
  const complete = Boolean(title.trim() && validDuration
    && (auto ? due && dueTime && earliest && from && until : fixedDay && fixedTime));

  function reset() {
    setError("");
    setSlots(undefined);
    select(0);
  }
  async function submit() {
    if (!complete || busy) return;
    const body = {
      title, duration: minutes, id: item?.id, version: item?.version, source,
      assistantVersion: selected?.version,
      ...(auto ? { deadline: `${due}T${dueTime}`, firstDay: earliest, availableFrom: from, availableUntil: until } : {}),
    };
    setError("");
    setBusy(true);
    try {
      if (auto && !proposed) {
        const list = await planningRequest<Slot[]>(library, "agenda/preview", "POST", body);
        setSlots(list);
        select(0);
      } else {
        const start = auto ? proposed!.start : `${fixedDay}T${fixedTime}`;
        const result = await planningRequest<AgendaItem>(library, "agenda", "PUT", { ...body, start });
        saved(result.start);
      }
    } catch (failure) {
      setError(errorText(failure));
      setSlots(undefined);
    } finally {
      setBusy(false);
    }
  }
  function remove(record: AgendaItem) {
    modal.confirm({
      title: "删除这项安排？",
      content: record.title,
      okText: "删除", cancelText: "返回", okButtonProps: { danger: true },
      async onOk() {
        setBusy(true);
        try {
          await planningRequest(library, `agenda/${record.id}?version=${record.version}`, "DELETE");
          saved(day);
        } catch (failure) { setError(errorText(failure)); }
        finally { setBusy(false); }
      },
    });
  }
  function timeField(label: string, value: string, set: (v: string) => void) {
    return <label>{label}<input value={value} onChange={(e) => { reset(); set(e.target.value); }}
      type="time" required disabled={busy} /></label>;
  }
  function changeDuration(value: string | null) {
    reset();
    setDuration(value ?? "");
  }
  // onInput also reports out-of-range text, so a stale valid duration cannot be submitted.
  const durationField = (
    <label>所需分钟
      <InputNumber<string> stringMode inputMode="numeric" min="1" max="1439" required disabled={busy}
        value={duration || null} changeOnBlur={false} onInput={changeDuration} onChange={changeDuration}
        aria-invalid={!validDuration} onKeyDownCapture={(e) => {
          // InputNumber would clamp an invalid duration before the form receives Enter.
          if (!validDuration && e.key === "Enter" && !e.nativeEvent.isComposing) {
            e.preventDefault();
            e.stopPropagation();
            setError("请填写 1 至 1439 之间的整数分钟。");
          }
        }} />
    </label>
  );
  return <Modal open centered width={514} footer={null} rootClassName="planning-modal agenda-modal"
    onCancel={close} closable={!busy} mask={{ closable: false }} keyboard={!busy}
    title={source ? "排入日程" : item ? "编辑日程" : "添加日程"}>
    <form className="agenda-editor" onSubmit={(e) => { e.preventDefault(); void submit(); }}
      onKeyDown={e => {
        // Enter confirms the field being edited. Only the action button submits.
        if (e.key === "Enter" && !e.nativeEvent.isComposing && e.target instanceof HTMLInputElement) e.preventDefault();
      }}>
      {source ? <blockquote className="agenda-quote">{draft?.quote}</blockquote>
        : <Segmented block disabled={busy} options={["固定时间", "智能安排"]} value={auto ? "智能安排" : "固定时间"}
          onChange={(v) => { reset(); setAuto(v === "智能安排"); }} />}
      <div className={auto ? "agenda-pair agenda-task" : undefined}>
        <label>事项<Input autoFocus={!source} required placeholder={auto ? "例如，整理参赛材料" : "例如，下午的实验课"}
          disabled={busy} value={title} onChange={(e) => { reset(); setTitle(clipTitle(e.target.value)); }} /></label>
        {auto && durationField}
      </div>
      {auto ? <>
        <div className="agenda-pair">
          <DateField label="截止日期" value={due} min={today} required disabled={busy}
            onChange={(v) => { reset(); setDue(v); }} />
          {timeField("截止时间", dueTime, setDueTime)}
        </div>
        {missingDate && !due ? <p className="agenda-note">原文只写了{draft?.monthDay}，请选择完整日期。</p>
          : missingTime && !dueTime && <p className="agenda-note">原文未写时刻，请填写计划完成时间。</p>}
        <details className="agenda-window">
          <summary>可用时段　{earliest === today ? "今天" : earliest || "选择日期"}起　{from} – {until}</summary>
          <DateField label="最早安排日期" value={earliest} min={today} required disabled={busy}
            onChange={(v) => { reset(); setEarliest(v); }} />
          <div className="agenda-pair agenda-pair--equal">
            {timeField("每日可用开始", from, setFrom)}
            {timeField("每日可用结束", until, setUntil)}
          </div>
        </details>
        {slots && (slots.length === 0
          ? <p role="status" className="agenda-error">空档不足，请缩短时长或调整可用时段。</p>
          : <fieldset className="agenda-options">
            <legend>在空档中选一个时间</legend>
            {slots.map((slot, i) => <label key={slot.start}>
              <input type="radio" checked={choice === i} onChange={() => select(i)} disabled={busy} name="slot" />
              <span>{weekLabel(slot.start)}</span>
              <b>{clock(slot.start)} – {clock(slot.end)}</b>
            </label>)}
          </fieldset>)}
      </> : <>
        <div className="agenda-pair">
          <DateField label="日期" value={fixedDay} required disabled={busy} onChange={(v) => { reset(); setFixedDay(v); }} />
          {timeField("开始时间", fixedTime, setFixedTime)}
        </div>
        {durationField}
        <p className="agenda-note">北京时间{complete && `　预计 ${wallTime(`${fixedDay}T${fixedTime}`).add(minutes, "minute").format("HH:mm")} 结束`}
          {item?.deadline && "。保存为固定时间后，将不再记录原任务的截止时间。"}</p>
      </>}
      {auto && <p className="agenda-note">北京时间{draft && " · 保存后不随原文变更"}</p>}
      {error && <p role="alert" className="agenda-error">{error}</p>}
      <footer>
        {item && <Button danger type="text" disabled={busy} onClick={() => remove(item)}>删除</Button>}
        <Button disabled={busy} onClick={close}>取消</Button>
        <Button type="primary" loading={busy} disabled={!complete || slots?.length === 0} htmlType="submit">
          {auto ? proposed ? "确认安排" : "查找空档" : "保存日程"}
        </Button>
      </footer>
    </form>
  </Modal>;
}

function Timeline({ day, current, now, disabled, toggle, edit }: {
  day: string; current: AgendaItem[]; now: string; disabled: boolean;
  toggle: (item: AgendaItem) => void; edit: (item?: AgendaItem) => void;
}) {
  if (!current.length) return <div className="agenda-space">
    <div className="agenda-blank">
      <strong>这一天还没有安排</strong>
      <span>可以先记下课程，再为手头的任务找个空档。</span>
      <button type="button" onClick={() => edit()}><PlusOutlined /> 添加第一项日程</button>
    </div>
  </div>;
  return <ol className="agenda-line">
    {current.map((entry, i) => {
      const gap = i ? lengthOf({start: current[i-1].end, end: entry.start}) : 0;
      const live = !entry.done && entry.start <= now && entry.end > now;
      return <li className={`${entry.done ? "is-done" : ""} ${live ? "is-live" : ""}`} key={entry.id}>
        {gap >= 15 && <span className="agenda-gap">空闲 {timeLabel(gap)}</span>}
        <div className="agenda-line-row">
          <time dateTime={entry.start}>{clock(entry.start)}<small>{clock(entry.end)}</small></time>
          <button type="button" className="agenda-text" aria-label={`编辑 ${entry.title}`} disabled={disabled} onClick={() => edit(entry)}>
            <strong>{entry.title}</strong>
            <span>
              {live && <b>进行中</b>}{entry.done && "已完成　"}{timeLabel(lengthOf(entry))}
              {entry.deadline && `　${wallTime(entry.deadline).format("M 月 D 日 HH:mm")} 截止`}
            </span>
          </button>
          <button type="button" className="agenda-check" role="checkbox" aria-checked={entry.done} disabled={disabled}
            aria-label={`完成 ${entry.title}`} onClick={() => toggle(entry)}>
            <span>{entry.done && <CheckOutlined />}</span>
          </button>
        </div>
      </li>;
    })}
    <li className="agenda-append"><button type="button" onClick={() => edit()}><PlusOutlined /> 为{datePart(now) === day ? "今天" : "这天"}再添一项</button></li>
  </ol>;
}

function WeekDownload({library, week}: {library: string; week: string}) {
  const {message} = App.useApp();
  const [busy, setBusy] = useState(false);
  const download = useRef<AbortController | null>(null);
  useEffect(() => () => download.current?.abort(), []);
  async function saveCalendar() {
    if (download.current) return;
    const controller = new AbortController();
    download.current = controller;
    setBusy(true);
    try {
      const rows = await planningRequest<AgendaItem[]>(library, `agenda?week=${week}`, "GET", undefined, controller.signal);
      if (controller.signal.aborted) return;
      if (!rows.length) { message.info("这周还没有日程。"); return; }
      const file = new Blob([calendarText(rows)], {type: "text/calendar;charset=utf-8"});
      const link = document.createElement("a");
      link.href = URL.createObjectURL(file);
      link.download = `栖语日程-${week}.ics`;
      link.click();
      window.setTimeout(() => URL.revokeObjectURL(link.href), 30000);
    } catch (e) {
      if (!controller.signal.aborted) message.error(errorText(e));
    } finally {
      download.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  return <Button type="text" className="agenda-export" icon={<DownloadOutlined />}
    title={`导出 ${week} 至 ${shift(week, 6)} 的日历文件 (.ics)`} loading={busy}
    onClick={() => void saveCalendar()}>导出本周</Button>;
}

export default function Agenda({ library, draft, onDraftHandled, onChange }: Props) {
  const [now, setNow] = useState(chinaNow);
  const today = datePart(now);
  const [day, pick] = useState(today);
  const [editing, setEditing] = useState<Editing>();
  const [refresh, reload] = useState(0);
  const [data, load] = useState<{ week: string; scope: string; items: AgendaItem[] }>();
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const { message } = App.useApp();
  const consumed = useRef<string | undefined>(undefined);
  const week = shift(day, -((wallTime(day).day() + 6) % 7));
  const records = data?.week === week && data.scope === library ? data.items : undefined;
  const current = records?.filter((item) => datePart(item.start) === day);
  const done = current?.filter((item) => item.done).length ?? 0;

  useEffect(() => {
    if (draft && draft.key !== consumed.current) {
      consumed.current = draft.key;
      const target = datePart(draft.slot?.start ?? chinaNow());
      if (draft.slot) pick(target);
      setEditing({ draft, day: target, auto: !draft.slot });
      onDraftHandled();
    }
  }, [draft, onDraftHandled]);
  useEffect(() => {
    const tick = window.setInterval(() => setNow(chinaNow()), 20000);
    function sync() {
      if (!document.hidden) { setNow(chinaNow()); reload((n) => n + 1); }
    }
    document.addEventListener("visibilitychange", sync);
    return () => { window.clearInterval(tick); document.removeEventListener("visibilitychange", sync); };
  }, []);
  useEffect(() => {
    let active = true;
    setError("");
    planningRequest<AgendaItem[]>(library, `agenda?week=${week}`).then((items) => {
      if (active) load({ week, items, scope: library });
    }).catch((failure) => { if (active) { load(undefined); setError(errorText(failure)); } });
    return () => { active = false; };
  }, [library, week, refresh]);

  function changed() {
    reload((n) => n + 1);
    onChange();
  }
  async function toggle(item: AgendaItem) {
    setSaving(true);
    try {
      await planningRequest(library, `agenda/${item.id}`, "PATCH", { version: item.version, done: !item.done });
      changed();
    } catch (failure) { message.error(errorText(failure)); reload((n) => n + 1); }
    finally { setSaving(false); }
  }
  return <section className="qiyu-agenda" aria-label="我的日程">
    <header className="agenda-upper">
      <div className="agenda-heading">
        <h2>我的日程</h2>
        {!!records?.length && <WeekDownload key={week} library={library} week={week} />}
      </div>
      <div>
        <Button icon={<PlusOutlined />} onClick={() => setEditing({ auto: false, day })}>固定日程</Button>
        <Button type="primary" icon={<ClockCircleOutlined />} onClick={() => setEditing({ auto: true, day })}>智能安排</Button>
      </div>
    </header>
    <div className="agenda-week">
      <div className="agenda-tools">
        <DatePicker aria-label="跳至日期" value={dayjs(day)} onChange={(v) => v && pick(v.format(iso))}
          minDate={dayjs("1901-01-01")} maxDate={dayjs("9998-12-20")} format="YYYY 年 M 月" inputReadOnly
          allowClear={false} variant="borderless" suffix={<CalendarOutlined />} classNames={{popup:{root:"qiyu-calendar"}}} />
        <button type="button" aria-label="上周" onClick={() => pick(shift(day, -7))}><LeftOutlined /></button>
        <button type="button" onClick={() => pick(today)}>今天</button>
        <button type="button" aria-label="下周" onClick={() => pick(shift(day, 7))}><RightOutlined /></button>
      </div>
      <div className="agenda-strip">
        {[...days].map((name, i) => {
          const date = shift(week, i);
          const count = records?.filter((item) => datePart(item.start) === date).length ?? 0;
          return <button key={date} type="button" onClick={() => pick(date)}
            aria-label={weekLabel(date) + (count ? `，${count} 项安排` : "")}
            aria-current={date === today ? "date" : undefined} aria-pressed={date === day}>
            <span>{name}</span>
            <b>{dayjs(date).date()}</b>
            <i>{Array.from({ length: Math.min(3, count) }, (_, j) => <em key={j} />)}</i>
          </button>;
        })}
      </div>
    </div>
    <div className="agenda-daytitle">
      <h3>{weekLabel(day)}</h3>
      <span>{current?.length ? `完成 ${done} / ${current.length}` : "北京时间"}</span>
    </div>
    {error ? <p className="agenda-error" role="alert">{error} <Button size="small" onClick={() => reload((n) => n + 1)}>重试</Button></p>
      : current ? <Timeline key={day} day={day} current={current} now={now} disabled={saving}
        toggle={toggle} edit={(item) => setEditing({ item, day, auto: Boolean(item?.deadline && item.start > now) })} />
      : <p role="status">正在查看本周日程…</p>}
    {editing && <AgendaEditor library={library} editing={editing}
      close={() => { setEditing(undefined); reload((n) => n + 1); }}
      saved={(start) => { setEditing(undefined); pick(datePart(start)); changed(); }} />}
  </section>;
}
