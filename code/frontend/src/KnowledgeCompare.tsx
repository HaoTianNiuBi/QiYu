import { useEffect, useRef, useState } from "react";
import { Button, Checkbox, Input, Modal } from "antd";
import { ArrowLeftOutlined, FileTextOutlined, PlusOutlined, ReadOutlined, SearchOutlined } from "@ant-design/icons";
import SourceReader from "./SourceReader";
import type { Excerpt, Match, Source } from "./SourceReader";
import { request } from "./api";
import type { KnowledgeFile } from "./api";
import "./knowledge-compare.css";

type Evidence = Excerpt & { text: string };
type Result = { sources: Source[]; rows: { field: string; cells: Evidence[] }[]; usedModel: boolean; notice: string };
type Props = {
  library: string; revision: number; files: KnowledgeFile[]; onFile: (id: string) => void; onUpload: () => void; onRefresh: () => void;
};
const defaults = ["报名截止", "提交截止", "参赛资格", "提交材料", "组队要求"];
const normalized = (field: string) => field.normalize("NFKC").toLowerCase().replace(/\s/g, "");
const failure = (e: unknown) => e instanceof Error ? e.message : "资料读取失败，请重试。";

function Comparison({ data, read }: { data: Result; read: (match: Match) => void }) {
  return <div className="comparison-table">
    <table aria-label="资料对比结果">
      <thead><tr><th scope="col">对比要点</th>
        {data.sources.map(source => <th scope="col" key={source.id}>{source.title}</th>)}
      </tr></thead>
      <tbody>{data.rows.map(row => <tr key={row.field} className={row.field.includes("截止") ? "compare-due" : undefined}>
        <th scope="row">{row.field}</th>
        {row.cells.map((cell, index) => {
          const source = data.sources[index];
          return <td key={source.id}>
            <strong className="compare-small-name">{source.title}</strong>
            {cell.quote ? <button title={cell.page ? "查看原文 · 第 " + cell.page + " 页" : "查看原文"}
              aria-label={source.title + "，" + row.field + "，" + cell.text + "，查看原文"}
              onClick={() => read({source, evidence: cell, field: row.field})}>
              <span>{cell.text.replace(/。$/, "")}</span>
              <ReadOutlined aria-hidden="true" />
            </button> : <span className="compare-missing">未找到依据</span>}
          </td>;
        })}
      </tr>)}</tbody>
    </table>
  </div>;
}

export default function KnowledgeCompare({library, revision, files, onFile, onUpload, onRefresh}: Props) {
  const [ids, setIds] = useState<string[]>([]);
  const [filter, setFilter] = useState("");
  const [fields, setFields] = useState(defaults);
  const [extra, setExtra] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<Result>();
  const [match, setMatch] = useState<Match>();
  const [askModel, setAskModel] = useState(false);
  const active = useRef<AbortController | null>(null);
  const heading = useRef<HTMLElement>(null);
  const selected = ids.flatMap(id => files.filter(file => file.id === id && file.status === "ready"));
  const visible = files.filter(f => normalized(f.title + f.filename).includes(normalized(filter)));
  const availableFields = [...defaults, ...fields.filter(field => !defaults.includes(field))];
  const newField = extra.trim();
  const duplicate = availableFields.some(field => normalized(field) === normalized(newField));
  const current = result && result.sources.every(s => selected.some(f => s.id === f.id && s.version === f.version));

  useEffect(() => {
    // An edit or a permission change can make old excerpts ineligible.
    setBusy(false);
    setResult(undefined);
    setAskModel(false);
    setMatch(undefined);
    return () => {
      active.current?.abort();
      active.current = null;
    };
  }, [revision]);
  useEffect(() => {
    if (result && !current) {
      setResult(undefined);
      setMatch(undefined);
      setError("资料已经变化，请重新对比。");
    }
  }, [current, result]);
  useEffect(() => {
    if (result) heading.current?.focus();
  }, [result]);

  function toggleFile(id: string) {
    const picked = selected.map(file => file.id);
    setIds(picked.includes(id) ? picked.filter(x => x !== id) : [...picked, id]);
  }
  function addField() {
    if (!newField || duplicate || fields.length >= 8) return;
    setFields([...fields, newField]);
    setExtra("");
  }
  async function compare(useModel: boolean) {
    if (active.current || selected.length < 2 || !fields.length) return;
    setAskModel(false);
    setError("");
    setMatch(undefined);
    setBusy(true);
    const controller = new AbortController();
    active.current = controller;
    try {
      const data = await request<Result>("/api/knowledge/" + encodeURIComponent(library) + "/compare", {
        method: "POST", signal: controller.signal,
        body: JSON.stringify({files: selected.map(({id, version}) => ({id, version})), fields, useModel}),
      });
      if (!controller.signal.aborted) setResult(data);
    } catch (e) {
      if (!controller.signal.aborted) {
        setError(failure(e));
        setResult(undefined);
        onRefresh();
      }
    } finally {
      if (active.current === controller) { active.current = null; setBusy(false); }
    }
  }

  const hasQuotes = result?.rows.some(row => row.cells.some(cell => cell.quote));
  const showNotice = !hasQuotes || result?.notice.includes("跳过") || result?.notice.includes("不可用");
  if (result && current) return <section className="knowledge-files compare-results" aria-label="对比结果" tabIndex={-1} ref={heading}>
    <header className="compare-toolbar">
      <Button type="text" icon={<ArrowLeftOutlined />} disabled={busy} onClick={() => setResult(undefined)}>重新选择</Button>
      <span className="compare-help"><ReadOutlined /> 点内容看原文</span>
      {result.usedModel ? <span role="status">DeepSeek 已复核</span> : hasQuotes &&
        <Button className="knowledge-main-action" loading={busy} onClick={() => setAskModel(true)}>DeepSeek 复核</Button>}
    </header>
    {showNotice && <p role="status" className="compare-notice">{result.notice}</p>}
    <Comparison data={result} read={setMatch} />
    {match && <SourceReader library={library} match={match} close={() => setMatch(undefined)}
      invalidate={() => { setMatch(undefined); setResult(undefined); onRefresh(); }} />}
    {askModel && <Modal open centered rootClassName="planning-modal knowledge-modal" title="请 DeepSeek 复核原文？"
      okText="发送摘录并复核" cancelText="取消" onCancel={() => setAskModel(false)} onOk={() => void compare(true)}>
      <p>将发送对比要点和 {selected.length} 份资料的候选摘录，每份最多 2,400 字。请确认可以交给 DeepSeek。</p>
    </Modal>}
  </section>;

  return <div className="compare-desk">
    <section className="knowledge-files compare-pick">
      <header className="knowledge-section-head">
        <h2>选择资料 <small>{selected.length} / 4</small></h2>
        <Button icon={<PlusOutlined />} disabled={busy} onClick={onUpload}>上传资料</Button>
      </header>
      {files.length === 0 ? <div className="knowledge-empty knowledge-empty-shelf">
        <FileTextOutlined /><p>上传至少两份资料</p>
      </div> : <>
        {(files.length > 6 || filter) && <Input className="compare-filter" allowClear prefix={<SearchOutlined />}
          placeholder="搜索标题或文件名" aria-label="搜索资料" value={filter} onChange={e => setFilter(e.target.value)} />}
        {!visible.length && <p className="knowledge-empty">没有匹配的资料。</p>}
        <ul className="knowledge-file-list">
          {visible.map(file => {
            const chosen = selected.some(s => s.id === file.id);
            return <li key={file.id} className={chosen ? "compare-chosen" : ""}>
              <Checkbox checked={chosen} disabled={busy || file.status !== "ready" || (!chosen && selected.length >= 4)}
                onChange={() => toggleFile(file.id)}>
                <span className="knowledge-file-body">
                  <strong>{file.title}</strong>
                  {file.status !== "ready" && <span className="knowledge-file-status">待核对</span>}
                </span>
              </Checkbox>
              <button className="knowledge-source-link" disabled={busy} onClick={() => onFile(file.id)}
                title={file.filename} aria-label={"查看 " + file.filename}>
                {file.filename.split(".").pop()?.toUpperCase()} <ReadOutlined />
              </button>
            </li>;
          })}
        </ul>
      </>}
    </section>
    <section className="compare-fields">
      <h2>对比要点</h2>
      <div className="compare-options" role="group" aria-label="对比要点">
        {availableFields.map(field => <Checkbox key={field} checked={fields.includes(field)}
          disabled={busy || (!fields.includes(field) && fields.length >= 8)}
          onChange={event => setFields(event.target.checked ? [...fields, field] : fields.filter(x => x !== field))}>
          {field}
        </Checkbox>)}
      </div>
      <form onSubmit={e => {e.preventDefault(); addField();}}>
        <Input aria-label="自定义要点" placeholder="添加要点，如专业要求" value={extra} maxLength={32} disabled={busy}
          onChange={e => setExtra(e.target.value)} />
        <Button aria-label="添加要点" icon={<PlusOutlined />} disabled={busy || !newField || duplicate || fields.length >= 8} htmlType="submit" />
      </form>
      {newField && <p role="status">{duplicate ? "已有此要点" :
        fields.length >= 8 ? "最多 8 项" : "按回车添加"}</p>}
      {error && <p role="alert" className="knowledge-error">{error}</p>}
      <Button className="knowledge-main-action" loading={busy} disabled={selected.length < 2 || !fields.length || !!newField}
        onClick={() => void compare(false)}>
        {selected.length < 2 ? (selected.length ? "再选 1 份资料" : "请选择 2 至 4 份资料") : !fields.length ? "请选择对比要点" : "开始对比"}
      </Button>
    </section>
  </div>;
}
