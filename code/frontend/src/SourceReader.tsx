import { useEffect, useRef, useState } from "react";
import { Button, Modal } from "antd";
import { CalendarOutlined, LeftOutlined, RightOutlined } from "@ant-design/icons";
import { useSourceSchedule } from "./SourceSchedule";
import { knowledgeDownload, readKnowledgeFile } from "./api";
import type { KnowledgeFile, KnowledgeFileDetail } from "./api";
import "./knowledge-compare.css";

export type Source = Pick<KnowledgeFile, "id" | "title" | "version">;
export type Excerpt = { quote: string; offset: number; page: number | null; canSchedule?: boolean };
export type Match = { source: Source; evidence: Excerpt; field: string };
type Find = {
  start: number; length: number; index: number; count: number;
  move: (index: number) => void; edit: () => void; busy: boolean;
};

export default function SourceReader({ library, match, close, invalidate, find }: {
  library: string; match: Match; close: () => void; invalidate: () => void; find?: Find;
}) {
  const {source, evidence: {quote, offset, page}, field} = match;
  const [file, setFile] = useState<KnowledgeFileDetail>();
  const [error, setError] = useState("");
  const marker = useRef<HTMLElement>(null);
  const schedule = useSourceSchedule(library, close);
  const scheduling = !!schedule.panel;

  useEffect(() => {
    // Revalidate on return from scheduling. Consecutive hits share one version of the text.
    if (scheduling) { setFile(undefined); return; }
    const controller = new AbortController();
    void readKnowledgeFile(library, source.id, controller.signal).then(data => {
      if (!controller.signal.aborted) setFile(data);
    }).catch(e => {
      if (!controller.signal.aborted) setError(e instanceof Error ? e.message : "资料读取失败，请重试。");
    });
    return () => controller.abort();
  }, [library, source.id, source.version, scheduling]);

  const changed = file && (file.id !== source.id || file.version !== source.version || file.status !== "ready"
    || file.text.slice(offset, offset + quote.length) !== quote);
  const start = offset + (find?.start ?? 0);
  const end = start + (find?.length ?? quote.length);
  const busy = find?.busy || !!schedule.pending;
  useEffect(() => {
    // Move only the text. Scrolling ancestors can hide the modal's close button on small screens.
    const mark = marker.current;
    const body = mark?.parentElement;
    if (mark && body) {
      const hit = mark.getBoundingClientRect();
      const box = body.getBoundingClientRect();
      body.scrollTop += hit.top - box.top + (hit.height - box.height) / 2;
    }
  }, [file, start, end, scheduling]);

  if (schedule.panel) return schedule.panel;
  return <Modal open centered width={670} rootClassName="planning-modal knowledge-modal reader-modal"
    title="核对原文" footer={null} onCancel={error || changed ? invalidate : close}>
    {error || changed ? <div className="knowledge-form">
      <p role="alert" className="knowledge-error">{error || (find ? "资料已更新，请重新查找。" : "资料已经变化，请重新对比。")}</p>
      <Button onClick={invalidate}>{find ? "刷新列表" : "返回选择资料"}</Button></div>
    : !file ? <p role="status">正在读取原文…</p> : <>
      <div className="compare-reader-head">
        <strong title={file.title}>{file.title}</strong>
        <div className="reader-location">
          <span>{field}　{page && "第 " + page + " 页　"}版本 {file.version}</span>
          {find && find.count > 1 && <div className="reader-moves">
            <Button type="text" icon={<LeftOutlined />} aria-label="上一处" title="上一处" disabled={busy}
              onClick={() => find.move((find.index + find.count - 1) % find.count)} />
            <span role="status">{find.index + 1} / {find.count}</span>
            <Button type="text" icon={<RightOutlined />} aria-label="下一处" title="下一处" disabled={busy}
              onClick={() => find.move((find.index + 1) % find.count)} />
          </div>}
        </div>
      </div>
      <div role="region" aria-label="资料正文" tabIndex={0} className="compare-reader">
        {file.text.slice(0, start)}<mark ref={marker}>{file.text.slice(start, end)}</mark>{file.text.slice(end)}
      </div>
      <div className="knowledge-attachment compare-reader-footer">
        <span title={file.filename}>{file.filename}</span>
        <a href={knowledgeDownload(library, file.id)} download={file.filename}>下载原件</a>
        {find && <Button type="link" size="small" disabled={busy} onClick={find.edit}>资料详情</Button>}
        {match.evidence.canSchedule && <Button className="knowledge-main-action" icon={<CalendarOutlined />}
          disabled={find?.busy} loading={!!schedule.pending} onClick={() => void schedule.open({
            kind: "file", id: file.id, version: file.version, offset, quote,
          })}>排入日程</Button>}
      </div>
    </>}
  </Modal>;
}
