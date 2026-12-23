import { useEffect, useRef, useState } from "react";
import { App, Button, Dropdown, Input, Modal, Select } from "antd";
import { CalendarOutlined, CheckOutlined, EllipsisOutlined, ExportOutlined, PlusOutlined, ReloadOutlined } from "@ant-design/icons";
import { useSourceSchedule } from "./SourceSchedule";
import { request } from "./api";
import { watchPath, type WatchSummary } from "./daily";
import "./page-watch.css";

type Watch = WatchSummary & {
  url: string; changedAt: number | null; before: string[]; after: string[]; truncated: boolean; canSchedule: boolean;
};
type Frequency = Watch["intervalHours"];
const options = [
  { value: 0, label: "仅手动检查" }, { value: 6, label: "每 6 小时" }, { value: 24, label: "每 24 小时" },
];
const date = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai", month: "long", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false,
});
const failure = (error: unknown) => error instanceof Error ? error.message : "暂时没能读取网页，请稍后重试。";

// Compare complete dates and amounts, so 21 日 → 26 日 never highlights just one digit.
function changedPart(text: string, other: string) {
  const parts = (line: string) => line.match(/(?:\d{4}\s*年\s*)?\d{1,2}\s*月\s*\d{1,2}\s*日|\d{1,2}:\d{2}|\d+(?:\.\d+)?|./gu) ?? [];
  const a = parts(text), b = parts(other);
  // Each displayed line is capped at 280 characters. Preserve unchanged text
  // between edits, even when the new page uses a different list separator.
  const common = Array.from({ length: a.length + 1 }, () => new Uint16Array(b.length + 1));
  for (let i = a.length - 1; i >= 0; i--) {
    for (let j = b.length - 1; j >= 0; j--) {
      common[i][j] = a[i] === b[j] ? 1 + common[i + 1][j + 1] : Math.max(common[i + 1][j], common[i][j + 1]);
    }
  }
  if (common[0][0] < 2) return text;
  const fragments = [];
  let i = 0, j = 0, from = 0;
  function appendChange(end: number) {
    const value = a.slice(from, end).join("");
    if (value) fragments.push(/^[\s、，。；和及]+$/u.test(value) ? value : <mark key={from}>{value}</mark>);
  }
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) {
      appendChange(i);
      fragments.push(a[i]);
      from = ++i;
      j++;
    } else if (common[i + 1][j] >= common[i][j + 1]) i++;
    else j++;
  }
  appendChange(a.length);
  return fragments;
}

function Changes({ item, schedule }: { item: Watch; schedule: ReturnType<typeof useSourceSchedule> }) {
  if (!item.changedAt) return null;
  const {before, after} = item;
  const column = (lines: string[], other: string[], label: string, name: string) => lines.length > 0 &&
    <div className={name}><div className="watch-column-heading"><h3>{label}</h3>
      {item.canSchedule && name === "watch-after" && <button className="daily-link" disabled={!!schedule.pending}
        onClick={() => void schedule.open({ kind: "watch", id: item.id, version: item.version })}>
        <CalendarOutlined /> 排入日程</button>}
    </div>
      {lines.map((line, i) => <p key={i}>{lines.length === other.length ? changedPart(line, other[i]) : line}</p>)}
    </div>;
  const content = <>
    <div className="watch-columns">
      {column(before, after, after.length ? "改动前" : "已移除", "watch-before")}
      {column(after, before, before.length ? "改动后" : "新增", "watch-after")}
    </div>
    {item.truncated && <p className="knowledge-hint">仅显示部分变化，请打开网页核对。</p>}
  </>;
  return item.unread ? content : <details className="watch-change">
    <summary>上次变化　{date.format(item.changedAt)}</summary>{content}
  </details>;
}

export default function PageWatch({ library, watches, onChanged }: {
  library: string; watches?: WatchSummary[]; onChanged: () => void;
}) {
  const { modal, message } = App.useApp();
  const schedule = useSourceSchedule(library, onChanged);
  const notify = (content: string) => message.success({key: "page-watch", content, duration: 2});
  const [list, setList] = useState<Watch[]>();
  const [attempt, setAttempt] = useState(0);
  const [error, setError] = useState("");
  const [editing, setEditing] = useState<Watch | "new">();
  const [frequency, setFrequency] = useState<Frequency>(0);
  const [busy, setBusy] = useState("");
  const [url, setUrl] = useState("");
  const [title, setTitle] = useState("");
  const path = watchPath(library);
  const mutation = useRef<AbortController | null>(null);
  const versions = watches?.map(w => w.id + ":" + w.version).join(",");
  const reload = () => setAttempt(n => n + 1);
  useEffect(() => () => mutation.current?.abort(), []);
  useEffect(() => {
    const controller = new AbortController();
    void request<Watch[]>(path, { signal: controller.signal }).then(rows => {
      if (!controller.signal.aborted) setList(rows);
    }).catch(e => {
      if (!controller.signal.aborted) { setList(undefined); setError(failure(e)); }
    });
    return () => controller.abort();
  }, [path, versions, attempt]);

  function edit(item: Watch | "new") {
    setError("");
    setEditing(item);
    setFrequency(item === "new" ? 0 : item.intervalHours);
    setTitle("");
    setUrl("");
  }

  async function change(action: "save" | "check" | "read" | "remove", item?: Watch) {
    if (mutation.current) return;
    const controller = new AbortController();
    mutation.current = controller;
    setBusy(action + (item?.id ?? ""));
    setError("");
    const suffix = item ? "/" + encodeURIComponent(item.id) : "";
    const route = path + suffix + (action === "remove" ? "?version=" + item!.version : action === "check" ? "/check" : "");
    const data = !item ? { url: url.trim(), title: title.trim(), intervalHours: frequency }
      : { version: item.version, ...(action === "check" ? { auto: false }
        : action === "read" ? { acknowledge: true }
        : { intervalHours: frequency, expectedIntervalHours: item.intervalHours }) };
    try {
      const result = await request<Watch>(route, {
        method: action === "remove" ? "DELETE" : !item || action === "check" ? "POST" : "PATCH",
        body: action === "remove" ? undefined : JSON.stringify(data), signal: controller.signal,
      });
      if (controller.signal.aborted) return;
      setList(current => !item ? [result, ...(current ?? [])] : (current ?? []).flatMap(row =>
        row.id !== item.id ? [row] : action === "remove" ? [] : [result]));
      setEditing(undefined);
      if (action === "save") notify(item ? "已更新检查频率" : "已关注");
      if (action === "check" && !result.error && !result.unread) notify("没有新变化");
      onChanged();
    } catch (e) {
      if (!controller.signal.aborted) { setError(failure(e)); reload(); }
    } finally {
      mutation.current = null;
      if (!controller.signal.aborted) setBusy("");
    }
  }

  function stop(item: Watch) {
    modal.confirm({
      title: "取消关注这个网页？", content: "将同时移除「" + item.title + "」在本库保存的网页正文和变化记录。",
      okText: "取消关注", cancelText: "继续关注", okButtonProps: { danger: true },
      onOk: () => change("remove", item),
    });
  }
  const close = () => { setEditing(undefined); setError(""); };
  return <section className="knowledge-files watch-pages" aria-label="网页关注">
    {!editing && error && <div className="knowledge-error" role="alert">{error}
      <Button type="link" onClick={() => {setError(""); reload();}}>重新读取</Button></div>}
    {!list && !error && <p role="status" className="knowledge-empty">正在读取关注列表…</p>}
    {list?.length === 0 && <div className="watch-empty">
      <h3>还没有关注的网页</h3>
      <p>添加公开通知页，对照报名时间和材料变化。</p>
    </div>}
    {list?.map(item => <article className="watch-item" key={item.id}>
      <div className="watch-line">
        <div>
          <h3><a href={item.url} rel="noopener noreferrer" target="_blank">{item.title} <ExportOutlined /></a></h3>
          <span className="watch-meta">{new URL(item.url).hostname}
            <time dateTime={new Date(item.checkedAt).toISOString()}>{date.format(item.checkedAt)} 检查</time>
            {item.intervalHours > 0 && <span>每 {item.intervalHours} 小时</span>}
          </span>
        </div>
        <div className="watch-actions">
          {item.unread && <button className="daily-link" disabled={!!busy} onClick={() => void change("read", item)}>
            <CheckOutlined /> 标为已读</button>}
          <Button disabled={!!busy} loading={busy === "check" + item.id} icon={<ReloadOutlined />}
            onClick={() => void change("check", item)}>立即检查</Button>
          <Dropdown trigger={["click"]} disabled={!!busy} menu={{ items: [
            { key: "schedule", label: "检查频率 · " + options.find(o => o.value === item.intervalHours)?.label,
              onClick: () => edit(item) },
            { key: "remove", label: "取消关注", danger: true, onClick: () => stop(item) },
          ] }}>
            <Button type="text" aria-label={"管理 " + item.title} title="管理关注" icon={<EllipsisOutlined />} />
          </Dropdown>
        </div>
      </div>
      {item.error && <p className="knowledge-error" role="alert">{item.error} 已保留上次内容。</p>}
      <Changes item={item} schedule={schedule} />
    </article>)}
    {list && <footer className="watch-add">
      <Button className="knowledge-main-action" icon={<PlusOutlined />} disabled={!!busy || list.length >= 12}
        onClick={() => edit("new")}>{list.length >= 12 ? "已关注 12 个网页" : "添加网页"}</Button>
    </footer>}
    {schedule.panel}
    {editing && <Modal centered open rootClassName="planning-modal knowledge-modal" width={480}
      title={editing === "new" ? "添加网页" : "调整检查频率"} footer={null} onCancel={close}
      closable={!busy} mask={{ closable: !busy }} keyboard={!busy}>
      <form className="knowledge-form" onSubmit={e => { e.preventDefault(); void change("save", editing === "new" ? undefined : editing); }}>
        {editing === "new" ? <>
          <label className="knowledge-field"><span>公开网页地址</span>
            <Input inputMode="url" autoFocus required disabled={!!busy} maxLength={2048}
              placeholder="https://www.example.edu.cn/news/1001.htm" value={url} onChange={e => setUrl(e.target.value)} />
          </label>
          <p className="knowledge-hint">仅限公开静态网页，请移除个人信息和口令。</p>
          <label className="knowledge-field"><span>名称（选填）</span>
            <Input value={title} onChange={e => setTitle(e.target.value)} disabled={!!busy} maxLength={100} placeholder="默认使用网页标题" />
          </label>
        </> : <strong>{editing.title}</strong>}
        <label className="knowledge-field"><span>检查频率</span>
          <Select<Frequency> aria-label="检查频率" options={options} value={frequency} disabled={!!busy} onChange={setFrequency} />
        </label>
        {frequency > 0 && <p className="knowledge-hint">仅在本库首页或今日安排可见时联网检查。</p>}
        {error && <p className="knowledge-error" role="alert">{error}</p>}
        <div className="knowledge-actions">
          <Button disabled={!!busy} onClick={close}>取消</Button>
          <Button loading={!!busy} className="knowledge-main-action" htmlType="submit"
            disabled={editing === "new" ? !url.trim() : editing.intervalHours === frequency}>
            {editing === "new" ? "读取并关注" : "保存频率"}
          </Button>
        </div>
      </form>
    </Modal>}
  </section>;
}
