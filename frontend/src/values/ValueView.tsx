import { useState, type ReactNode } from "react";
import { api, type ValueData, type ValueSummary } from "../api";
import { useAsync } from "../hooks";
import { callLabel, fmtNum, resolveNode, shortType } from "../format";
import { useApp } from "../state";
import { ArrayView } from "./ArrayView";
import { Histogram, LinePlot } from "./charts";

const KIND_CLASS: Record<string, string> = {
  int: "num", float: "num", complex: "num", bool: "kw", none: "kw", str: "str",
  exception: "err", ndarray: "arr", tensor: "arr",
};

/** One-line chip: type + repr (+ thumbnail). */
export function ValueChip({ v }: { v: ValueSummary | ValueData | null }) {
  if (!v) return <span className="muted">–</span>;
  const thumb = (v as ValueSummary).thumb ?? (v as ValueData).image?.blob;
  return (
    <span className={`vchip k-${KIND_CLASS[v.kind] ?? "obj"}`} title={`${v.type}: ${v.repr}`}>
      {thumb ? <img className="thumb" src={api.blobUrl(thumb)} alt="" /> : null}
      <span className="vtype">{shortType(v.type)}</span>
      <span className="vrepr">{v.repr}</span>
    </span>
  );
}

/** Expandable row: name, chip; click to load the full snapshot. */
export function ValueRow({ name, v, highlight, defaultOpen = false, action, children }: {
  name: string; v: ValueSummary | null; highlight?: boolean; defaultOpen?: boolean;
  /** extra control at the right end of the row */
  action?: ReactNode;
  /** extra content below the row (e.g. a history) */
  children?: ReactNode;
}) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div className={`vrow${highlight ? " changed" : ""}`}>
      <div className="vrow-head" onClick={() => v && setOpen(!open)}>
        <span className="caret">{v ? (open ? "▾" : "▸") : " "}</span>
        <span className="vname">{name}</span>
        <ValueChip v={v} />
        {action && (
          <span className="vrow-action" onClick={(e) => e.stopPropagation()}>
            {action}
          </span>
        )}
      </div>
      {children}
      {open && v && (
        <div className="vrow-body">
          <ValueById id={v.id} />
        </div>
      )}
    </div>
  );
}

const TRIVIAL = new Set(["none", "bool", "int", "float", "complex", "str", "bytes", "leaf", "function", "class", "module"]);

export function ValueById({ id }: { id: number }) {
  const { data, error } = useAsync(() => api.value(id), [id]);
  if (error) return <div className="error">{error}</div>;
  if (!data) return <div className="muted">loading…</div>;
  return (
    <>
      <ValueBody data={data} depth={0} />
      {!TRIVIAL.has(data.kind) && <ValueUses id={id} />}
    </>
  );
}

const ROLE_LABEL: Record<string, string> = { arg: "passed into", ret: "returned by", exc: "raised by", local: "variable in" };

/** Where the same value (same content) shows up in the run: follows data between calls. */
function ValueUses({ id }: { id: number }) {
  const { runId, project, openCall, setStepIdx } = useApp();
  const { data } = useAsync(() => (runId === null ? null : api.valueUses(id, runId)), [id, runId]);
  if (!data || !project || data.items.length < 2) return null; // only interesting if it travels
  return (
    <div className="value-uses">
      <div className="muted">
        Where this value goes: every place the same value appears, in time order ({data.items.length}
        {data.truncated ? "+" : ""}). Click to open.
      </div>
      {data.items.map((u, i) => (
        <div
          key={i}
          className="value-use"
          onClick={() => {
            openCall(u.call_id, resolveNode(project, u.node_id) ?? u.node_id);
            if (u.step !== null) setStepIdx(u.step);
          }}
          title="open this call"
        >
          <span className={`use-role role-${u.role}`}>{ROLE_LABEL[u.role]}</span>
          <span className="call-fn">{callLabel(project, u)}</span>
          {u.name && <span className="vname">{u.role === "arg" ? `as ${u.name}` : u.name}</span>}
          {u.step !== null && <span className="muted">step {u.step + 1}</span>}
          <span className="muted">#{u.call_id}</span>
        </div>
      ))}
    </div>
  );
}

function Nested({ name, data, depth }: { name: string; data: ValueData; depth: number }) {
  const expandable = !["none", "bool", "int", "float", "complex", "leaf", "function", "class", "module"].includes(data.kind)
    && !(data.kind === "str" && (data.len ?? 0) <= 80);
  const [open, setOpen] = useState(false);
  return (
    <div className="vrow nested">
      <div className="vrow-head" onClick={() => expandable && setOpen(!open)}>
        <span className="caret">{expandable ? (open ? "▾" : "▸") : " "}</span>
        <span className="vname">{name}</span>
        <ValueChip v={data} />
      </div>
      {open && (
        <div className="vrow-body">
          <ValueBody data={data} depth={depth + 1} />
        </div>
      )}
    </div>
  );
}

export function ValueBody({ data, depth }: { data: ValueData; depth: number }) {
  switch (data.kind) {
    case "ndarray":
    case "tensor":
      if (data.shape) return <ArrayView data={data} />;
      return <pre className="code">{JSON.stringify(data.values ?? data.repr)}</pre>;
    case "str":
      return (
        <div>
          <div className="muted">{data.len?.toLocaleString()} characters{data.truncated ? " (truncated)" : ""}</div>
          <pre className="code wrap">{data.value}</pre>
        </div>
      );
    case "bytes":
      return (
        <div>
          <div className="muted">{data.len?.toLocaleString()} bytes</div>
          <pre className="code wrap">{data.hex}</pre>
        </div>
      );
    case "sequence":
    case "set":
      return (
        <div className="vlist">
          <div className="muted">
            {data.type} · {data.len?.toLocaleString()} items{data.truncated ? ` (showing ${data.items.length})` : ""}
          </div>
          {(data.items as ValueData[]).map((it, i) => (
            <Nested key={i} name={data.fields?.[i] ?? (data.kind === "set" ? "•" : `[${i}]`)} data={it} depth={depth} />
          ))}
        </div>
      );
    case "mapping":
      return (
        <div className="vlist">
          <div className="muted">
            {data.type} · {data.len?.toLocaleString()} entries{data.truncated ? ` (showing ${data.entries.length})` : ""}
          </div>
          {(data.entries as [string, ValueData][]).map(([k, v], i) => (
            <Nested key={i} name={k} data={v} depth={depth} />
          ))}
        </div>
      );
    case "object":
      return (
        <div className="vlist">
          <div className="muted">{data.type}</div>
          {(data.attrs as [string, ValueData][]).length === 0 && <div className="muted">no attributes</div>}
          {(data.attrs as [string, ValueData][]).map(([k, v]) => (
            <Nested key={k} name={`.${k}`} data={v} depth={depth} />
          ))}
          {data.truncated && <div className="muted">… more attributes</div>}
        </div>
      );
    case "nn_module":
      return (
        <div className="vlist">
          <div className="muted">
            {data.type} · {data.param_count.toLocaleString()} parameters · {data.training ? "train" : "eval"} mode
          </div>
          <table className="kv-table">
            <thead><tr><th>parameter</th><th>shape</th><th>dtype</th><th>‖w‖</th><th>‖grad‖</th></tr></thead>
            <tbody>
              {(data.params as { name: string; shape: number[]; dtype: string; requires_grad: boolean; norm?: number; grad_norm?: number }[]).map((p) => (
                <tr key={p.name}>
                  <td>{p.name}</td>
                  <td>({p.shape.join(", ")})</td>
                  <td>{p.dtype}{p.requires_grad ? "" : " (frozen)"}</td>
                  <td className="num">{p.norm !== undefined ? fmtNum(p.norm, 4) : "–"}</td>
                  <td className="num">{p.grad_norm !== undefined ? fmtNum(p.grad_norm, 4) : "–"}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <details><summary>module tree</summary><pre className="code">{data.text}</pre></details>
        </div>
      );
    case "dataframe":
      return (
        <div className="vlist">
          <div className="muted">{data.shape[0].toLocaleString()} rows × {data.shape[1]} columns{data.truncated ? " (first rows shown)" : ""}</div>
          <div className="table-scroll">
            <table className="kv-table">
              <thead>
                <tr><th></th>{(data.columns as string[]).map((c, i) => <th key={i} title={data.dtypes[i]}>{c}<div className="muted">{data.dtypes[i]}</div></th>)}</tr>
              </thead>
              <tbody>
                {(data.rows as string[][]).map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j}>{c}</td>)}</tr>)}
              </tbody>
            </table>
          </div>
        </div>
      );
    case "series":
      return (
        <div className="vlist">
          <div className="muted">{data.len.toLocaleString()} values · {data.dtype}</div>
          {data.series && <LinePlot values={data.series.values} xStep={data.series.x_step} />}
          {data.hist && <Histogram edges={data.hist.edges} counts={data.hist.counts} />}
          <table className="kv-table"><tbody>{(data.head as string[][]).map(([i, v], k) => <tr key={k}><td>{i}</td><td>{v}</td></tr>)}</tbody></table>
        </div>
      );
    case "image":
      return (
        <div>
          <div className="muted">{data.mode} · {data.size.join(" × ")} px</div>
          <div className="img-wrap"><img className="array-img" src={api.blobUrl(data.image.blob)} alt="image" /></div>
        </div>
      );
    case "exception":
      return (
        <div className="exc">
          <div className="error"><b>{data.type}</b>: {data.message}</div>
          {(data.traceback as { file: string; line: number; name: string; code: string }[]).map((f, i) => (
            <div key={i} className="tb-frame">
              <span className="muted">{f.file.split(/[\\/]/).slice(-2).join("/")}:{f.line}</span> in <b>{f.name}</b>
              {f.code && <pre className="code">{f.code}</pre>}
            </div>
          ))}
        </div>
      );
    default:
      return (
        <div>
          <pre className="code wrap">{data.repr}</pre>
          {data.error && <div className="error">snapshot error: {data.error}</div>}
        </div>
      );
  }
}
