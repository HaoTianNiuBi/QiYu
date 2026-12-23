import { useEffect, useRef, useState } from "react";
import { App, Button, Input, Select } from "antd";
import { ArrowRightOutlined, FileTextOutlined, FolderOpenOutlined, PlusOutlined, SearchOutlined, TrophyOutlined } from "@ant-design/icons";
import { request } from "./api";
import type { KnowledgeFile, KnowledgeKind } from "./api";
import SourceReader from "./SourceReader";
import type { Excerpt } from "./SourceReader";

const kinds: Record<KnowledgeKind, string> = { notice: "竞赛通知", award: "获奖证书", other: "其他资料" };
export const kindOptions = (Object.keys(kinds) as KnowledgeKind[]).map(value => ({value, label: kinds[value]}));
const dateFormat = new Intl.DateTimeFormat("zh-CN");
type Range = [number, number] | null;
type Hit = Excerpt & { start: number; length: number };
type Result = {
  semantic?: boolean;
  id: string; version: number; count: number; titleMatch: Range; filenameMatch: Range; hit: Hit | null;
};
type Props = {
  library: string; files: KnowledgeFile[]; revision: string;
  onFile: (id: string) => void; onUpload: () => void; onRefresh: () => void;
};
type Filter = { query: string; kind: KnowledgeKind | null };

function search(library: string, filter: Filter, signal: AbortSignal, fileId?: string, index?: number) {
  return request<{items: Result[]}>("/api/knowledge/" + encodeURIComponent(library) + "/search", {
    method: "POST", signal, body: JSON.stringify({...filter, fileId, index}),
  });
}

function highlight(text: string, range?: Range, excerpt = false) {
  if (!range) return text;
  const [start, length] = range;
  const before = text.slice(0, start);
  const after = text.slice(start + length);
  return <>{excerpt && before.length > 23 ? "…" + [...before].slice(-20).join("") : before}
    <mark>{text.slice(start, start + length)}</mark>
    {excerpt && after.length > 43 ? [...after].slice(0, 40).join("") + "…" : after}</>;
}

function FileRow({file, result, open}: {file: KnowledgeFile; result?: Result; open: () => void}) {
  const hit = result?.hit;
  return <li>
    <button type="button" className="knowledge-file-row" onClick={open}>
      <span className={"knowledge-file-icon knowledge-file-icon--" + file.kind}>
        {file.kind === "award" ? <TrophyOutlined aria-hidden="true" /> : <FileTextOutlined aria-hidden="true" />}
      </span>
      <span className="knowledge-file-body">
        <strong title={file.title}>{highlight(file.title, result?.titleMatch, true)}</strong>
        {result?.filenameMatch && !result.titleMatch &&
          <span className="shelf-line" title={file.filename}>{highlight(file.filename, result.filenameMatch, true)}</span>}
        {hit && <span className="shelf-line">{result?.semantic ? hit.quote : highlight(hit.quote, [hit.start, hit.length], true)}</span>}
        <span className="knowledge-file-meta">
          <span>{kinds[file.kind]}</span>
          {result?.semantic && <span>意思相近</span>}
          {hit?.page && <span>第 {hit.page} 页</span>}
          {hit && result.count > 1 && <span>{result.count} 处</span>}
          {file.status === "needs_text" && <span className="knowledge-file-status">待补文字</span>}
          {file.status === "partial" && <span className="knowledge-file-status">仅读取部分 · 待核对</span>}
        </span>
      </span>
      {!result && <time dateTime={new Date(file.updated).toISOString()}>{dateFormat.format(file.updated)}</time>}
      <ArrowRightOutlined aria-hidden="true" className="knowledge-file-open" />
    </button>
  </li>;
}

function SearchResults({library, files, query, kind, onFile, onRefresh}: Props & Filter) {
  const [results, setResults] = useState<Result[]>();
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [selection, select] = useState<{file: KnowledgeFile; hit: Hit; count: number; index: number}>();
  const [moving, setMoving] = useState(false);
  const navigation = useRef<AbortController | null>(null);
  const {message} = App.useApp();

  useEffect(() => {
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      setLoading(true);
      void search(library, {query, kind}, controller.signal).then(({items}) => {
        if (!controller.signal.aborted) setResults(items);
      }).catch(e => {
        if (!controller.signal.aborted) setError(e instanceof Error ? e.message : "搜索失败，请重试。");
      });
    }, 180);
    return () => {
      clearTimeout(timer);
      controller.abort();
      navigation.current?.abort();
    };
  }, [library, query, kind]);

  function close() {
    navigation.current?.abort();
    setMoving(false);
    select(undefined);
  }
  function refresh() {
    close();
    onRefresh();
  }
  async function move(index: number) {
    if (!selection || moving) return;
    const {file} = selection;
    const controller = new AbortController();
    navigation.current = controller;
    setMoving(true);
    try {
      const {items: [item]} = await search(library, {query, kind}, controller.signal, file.id, index);
      if (controller.signal.aborted) return;
      if (!item?.hit || item.id !== file.id || item.version !== file.version) {
        message.info("资料已变化，已重新查找。");
        refresh();
      } else select({file, hit: item.hit, index, count: item.count});
    } catch (e) {
      if (!controller.signal.aborted) message.error(e instanceof Error ? e.message : "查找失败，请重试。");
    } finally {
      if (!controller.signal.aborted) setMoving(false);
    }
  }
  if (error) return <div className="knowledge-load-error" role="alert">{error}<Button onClick={refresh}>重试</Button></div>;
  if (!results) return <p role="status" className="knowledge-empty">{loading && "正在查找…"}</p>;
  const byId = new Map(files.map(file => [file.id, file]));
  const rows = results.flatMap(result => {
    const file = byId.get(result.id);
    return file && file.version === result.version ? [{file, result}] : [];
  });
  if (rows.length !== results.length) return <div className="knowledge-load-error" role="status">
    资料已变化<Button onClick={refresh}>刷新列表</Button>
  </div>;
  if (!rows.length) return <p role="status" className="knowledge-empty">没找到相关资料</p>;
  return <>
    <span role="status" className="sr-only">找到 {rows.length} 份资料</span>
    <ul className="knowledge-file-list shelf-results">
      {rows.map(({file, result}) => <FileRow key={file.id} file={file} result={result}
        open={() => result.hit ? select({file, hit: result.hit, count: result.count, index: 0}) : onFile(file.id)} />)}
    </ul>
    {selection && <SourceReader library={library} close={close} invalidate={refresh}
      match={{source: selection.file, field: kinds[selection.file.kind], evidence: selection.hit}}
      find={{...selection, ...selection.hit, busy: moving, move, edit: () => { close(); onFile(selection.file.id); }}} />}
  </>;
}

export default function KnowledgeShelf(props: Props) {
  const {files, onUpload, onFile, revision} = props;
  const [input, setInput] = useState("");
  const [kind, setKind] = useState<KnowledgeKind | "all">("all");
  const query = input.trim();
  const visible = kind === "all" ? files : files.filter(file => file.kind === kind);
  const empty = !files.length;
  return <section aria-labelledby="knowledge-files-title" className="knowledge-files">
    <div className={"knowledge-section-head" + (empty ? "" : " shelf-toolbar")}>
      <h2 className={empty ? "" : "sr-only"} id="knowledge-files-title">资料列表</h2>
      {!empty && <>
        <Input aria-label="搜索资料" placeholder="搜标题、原文或直接提问" prefix={<SearchOutlined />} allowClear
          value={input} onChange={e => setInput(e.target.value)} maxLength={80} autoComplete="off" spellCheck={false}
          onKeyDown={e => { if (e.key === "Escape" && !e.nativeEvent.isComposing) setInput(""); }} />
        <Select aria-label="按类别筛选" value={kind} onChange={setKind}
          options={[{value: "all", label: "全部类别"}, ...kindOptions]} />
      </>}
      <Button className="knowledge-main-action" icon={<PlusOutlined aria-hidden="true" />} onClick={onUpload}>上传资料</Button>
    </div>
    {empty ? <div className="knowledge-empty knowledge-empty-shelf">
      <FolderOpenOutlined aria-hidden="true" />
      <p>上传竞赛通知或获奖证书，聊天时就可以引用。</p>
    </div> : query ?
      <SearchResults key={JSON.stringify([revision, query, kind])} {...props} query={query} kind={kind === "all" ? null : kind} />
    : visible.length ? <ul className="knowledge-file-list">
      {visible.map(file => <FileRow key={file.id} file={file} open={() => onFile(file.id)} />)}
    </ul> : <p role="status" className="knowledge-empty">暂无这类资料</p>}
  </section>;
}
