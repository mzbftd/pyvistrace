import { useEffect, useMemo, useRef, useState } from "react";
import { api, type RenderInfo, type ValueData } from "../api";
import { fmtBytes, fmtNum } from "../format";
import { ColorBar, Histogram, LinePlot } from "./charts";

type Mode = "heatmap" | "rgb" | "grid";
/** Per axis: "v" = shown in the image, number = fixed index. */
type AxisRole = "v" | number;

function defaultRoles(shape: number[], mode: Mode): AxisRole[] {
  const keep = mode === "heatmap" ? 2 : 3;
  return shape.map((_, i) => (i >= shape.length - keep ? "v" : 0));
}

function defaultMode(data: ValueData): Mode {
  const m = data.image?.mode;
  if (m === "rgb" || m === "grid") return m;
  return "heatmap";
}

function selString(roles: AxisRole[]) {
  return roles.map((r) => (r === "v" ? ":" : String(r))).join(",");
}

function StatsTable({ s }: { s: Record<string, number | boolean> }) {
  const rows: [string, string][] = [];
  for (const k of ["min", "max", "mean", "std"] as const) if (k in s) rows.push([k, fmtNum(s[k] as number, 5)]);
  if (s.nan) rows.push(["NaN", String(s.nan)]);
  if (s.inf) rows.push(["±inf", String(s.inf)]);
  if (s.zeros !== undefined) rows.push(["zeros", String(s.zeros)]);
  return (
    <div className="stats">
      {rows.map(([k, v]) => (
        <div key={k} className={k === "NaN" || k === "±inf" ? "warn" : ""}>
          <span>{k}</span>
          <b>{v}</b>
        </div>
      ))}
      {s.sampled && <div className="muted">(sampled)</div>}
    </div>
  );
}

function SmallTable({ values }: { values: unknown }) {
  if (!Array.isArray(values)) return <code>{String(values)}</code>;
  const rows = (Array.isArray(values[0]) ? values : [values]) as unknown[][];
  if (rows.some((r) => Array.isArray(r[0]))) return <code className="wrap">{JSON.stringify(values)}</code>;
  return (
    <table className="num-table">
      <tbody>
        {rows.map((r, i) => (
          <tr key={i}>
            {r.map((v, j) => (
              <td key={j}>{typeof v === "number" ? fmtNum(v, 4) : String(v)}</td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Slicer({ data }: { data: ValueData }) {
  const shape: number[] = data.shape;
  const blob: number = data.data.blob;
  const [mode, setMode] = useState<Mode>(defaultMode(data));
  const [roles, setRoles] = useState<AxisRole[]>(() => defaultRoles(shape, defaultMode(data)));
  const [cmap, setCmap] = useState("auto");
  const [channelAxis, setChannelAxis] = useState<number | null>(null);
  const [bgr, setBgr] = useState<boolean>(data.image?.channel_order === "bgr");
  const [img, setImg] = useState<{ url: string; info: RenderInfo } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [zoom, setZoom] = useState<number | "fit">("fit");
  const [cells, setCells] = useState<{ shape: number[]; values: (number | string | boolean)[] } | null>(null);
  const [hover, setHover] = useState<string | null>(null);
  const imgRef = useRef<HTMLImageElement | null>(null);

  const keep = mode === "heatmap" ? 2 : 3;
  const viewAxes = roles.map((r, i) => (r === "v" ? i : -1)).filter((i) => i >= 0);
  const valid = viewAxes.length === keep || (keep === 2 && viewAxes.length === 1);
  const sel = selString(roles);
  // channel axis is given relative to the kept axes
  const rgbAxes = viewAxes.filter((a) => shape[a] === 3 || shape[a] === 4);
  const chan = mode === "rgb" ? channelAxis ?? (rgbAxes.length ? rgbAxes[rgbAxes.length - 1] : null) : null;

  useEffect(() => {
    if (!valid) return;
    let cancelled = false;
    let url: string | null = null;
    const ca = chan !== null ? viewAxes.indexOf(chan) : null;
    api
      .render(blob, sel, mode, cmap, ca, mode === "rgb" && bgr)
      .then((r) => {
        url = r.url;
        if (!cancelled) {
          setImg(r);
          setErr(null);
        } else URL.revokeObjectURL(r.url);
      })
      .catch((e) => !cancelled && setErr(String(e.message ?? e)));
    return () => {
      cancelled = true;
      if (url) setTimeout(() => URL.revokeObjectURL(url!), 30000);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [blob, sel, mode, cmap, chan, valid, bgr]);

  // raw values for hover read-out when the view is a plain 2-D slice
  useEffect(() => {
    setCells(null);
    if (mode !== "heatmap" || !valid) return;
    const size = viewAxes.reduce((p, a) => p * shape[a], 1);
    if (size > 262144) return;
    let cancelled = false;
    api.cells(blob, sel).then((c) => !cancelled && setCells(c)).catch(() => {});
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [blob, sel, mode, valid]);

  const changeMode = (m: Mode) => {
    setMode(m);
    setRoles(defaultRoles(shape, m));
    setChannelAxis(null);
  };

  const onMove = (e: React.MouseEvent<HTMLImageElement>) => {
    if (!img) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const px = Math.floor(((e.clientX - rect.left) / rect.width) * img.info.width);
    const py = Math.floor(((e.clientY - rect.top) / rect.height) * img.info.height);
    const sub = img.info.shape;
    if (img.info.mode === "heatmap" && sub.length >= 1) {
      const h = sub.length === 2 ? sub[0] : 1, w = sub[sub.length - 1];
      const y = Math.min(h - 1, Math.floor((py * h) / img.info.height));
      const x = Math.min(w - 1, Math.floor((px * w) / img.info.width));
      const v = cells && !("truncated" in cells && (cells as { truncated?: boolean }).truncated) ? cells.values[y * w + x] : undefined;
      setHover(`[${sub.length === 2 ? `${y}, ` : ""}${x}]${v !== undefined ? ` = ${typeof v === "number" ? fmtNum(v, 6) : v}` : ""}`);
    } else if (img.info.mode === "grid" && img.info.cols && img.info.tile_w && img.info.tile_h) {
      const g = img.info.gap ?? 0;
      const col = Math.floor(px / (img.info.tile_w + g)), row = Math.floor(py / (img.info.tile_h + g));
      const t = row * img.info.cols + col;
      if (t < (img.info.tiles ?? 0)) {
        const sy = Math.floor(((py % (img.info.tile_h + g)) * sub[1]) / img.info.tile_h);
        const sx = Math.floor(((px % (img.info.tile_w + g)) * sub[2]) / img.info.tile_w);
        setHover(`tile ${t} · [${t}, ${sy}, ${sx}]`);
      } else setHover(null);
    } else {
      const h = sub[0], w = sub[1];
      setHover(`[${Math.floor((py * h) / img.info.height)}, ${Math.floor((px * w) / img.info.width)}]`);
    }
  };

  const displayW = img ? (zoom === "fit" ? undefined : img.info.width * zoom) : undefined;

  return (
    <div className="slicer">
      <div className="slicer-controls">
        <label>
          view{" "}
          <select value={mode} onChange={(e) => changeMode(e.target.value as Mode)}>
            <option value="heatmap">2-D heatmap</option>
            {shape.length >= 3 && <option value="rgb">RGB image</option>}
            {shape.length >= 3 && <option value="grid">channel grid</option>}
          </select>
        </label>
        {mode === "rgb" && (
          <label title="OpenCV keeps colour images in BGR order">
            channels{" "}
            <select value={bgr ? "bgr" : "rgb"} onChange={(e) => setBgr(e.target.value === "bgr")}>
              <option value="rgb">RGB</option>
              <option value="bgr">BGR (OpenCV)</option>
            </select>
          </label>
        )}
        {mode !== "rgb" && (
          <label>
            colors{" "}
            <select value={cmap} onChange={(e) => setCmap(e.target.value)}>
              <option value="auto">auto</option>
              <option value="viridis">viridis</option>
              <option value="magma">magma</option>
              <option value="gray">gray</option>
              <option value="diverging">diverging (±)</option>
            </select>
          </label>
        )}
        <span className="zoom">
          {(["fit", 1, 2, 4, 8] as const).map((z) => (
            <button key={z} className={zoom === z ? "on" : ""} onClick={() => setZoom(z)}>
              {z === "fit" ? "fit" : `${z}×`}
            </button>
          ))}
        </span>
      </div>
      {shape.length > 2 && (
        <div className="axes">
          {shape.map((size, i) => (
            <div key={i} className="axis-row">
              <span className="axis-name">axis {i}</span>
              <span className="muted">({size})</span>
              <button
                className={roles[i] === "v" ? "on" : ""}
                onClick={() => setRoles(roles.map((r, j) => (j === i ? (r === "v" ? 0 : "v") : r)))}
                title="show this axis in the image, or fix it to one index"
              >
                {roles[i] === "v" ? (mode === "rgb" && chan === i ? "channels" : "shown") : "index"}
              </button>
              {roles[i] !== "v" && (
                <>
                  <input
                    type="range" min={0} max={size - 1} value={roles[i] as number}
                    onChange={(e) => setRoles(roles.map((r, j) => (j === i ? Number(e.target.value) : r)))}
                  />
                  <span className="axis-idx">{roles[i]}</span>
                </>
              )}
              {mode === "rgb" && roles[i] === "v" && (size === 3 || size === 4) && chan !== i && (
                <button onClick={() => setChannelAxis(i)}>use as channels</button>
              )}
            </div>
          ))}
          {!valid && <div className="warn">Show exactly {keep} axes for this view.</div>}
        </div>
      )}
      {err && <div className="error">{err}</div>}
      {img && (
        <div className="img-wrap">
          <img
            ref={imgRef}
            src={img.url}
            className="array-img"
            style={displayW ? { width: displayW, maxWidth: "none" } : { width: "100%", maxWidth: Math.max(img.info.width, 480) }}
            onMouseMove={onMove}
            onMouseLeave={() => setHover(null)}
            alt="array preview"
          />
        </div>
      )}
      <div className="img-foot">
        {img?.info.cmap && img.info.vmin !== undefined && img.info.vmax !== undefined && (
          <ColorBar cmap={img.info.cmap} vmin={img.info.vmin} vmax={img.info.vmax} />
        )}
        {img?.info.scale && <span className="muted">scale {img.info.scale}</span>}
        {img && (img.info.shape[0] > img.info.height || (img.info.shape[1] ?? 0) > img.info.width) && img.info.mode !== "grid" && (
          <span className="muted">downsampled for display</span>
        )}
        <span className="hover-read">{hover ?? " "}</span>
      </div>
    </div>
  );
}

export function ArrayView({ data }: { data: ValueData }) {
  const shape: number[] = data.shape ?? [];
  const canSlice = !!data.data?.blob && shape.length >= 2;
  const header = useMemo(() => {
    const bits = [`shape (${(data.shape ?? []).join(", ")})`, data.dtype];
    if (data.device) bits.push(data.device);
    if (data.requires_grad) bits.push("requires_grad");
    if (data.grad_fn) bits.push(`grad_fn ${data.grad_fn}`);
    if (data.nbytes !== undefined) bits.push(fmtBytes(data.nbytes));
    return bits.filter(Boolean).join(" · ");
  }, [data]);
  return (
    <div className="array-view">
      <div className="array-head">{header}</div>
      {data.stats && <StatsTable s={data.stats} />}
      {canSlice ? (
        <Slicer data={data} />
      ) : (
        data.image?.blob && (
          <div className="img-wrap">
            <img src={api.blobUrl(data.image.blob)} className="array-img" alt="array preview" />
          </div>
        )
      )}
      {data.series && <LinePlot values={data.series.values} xStep={data.series.x_step} />}
      {data.hist && <Histogram edges={data.hist.edges} counts={data.hist.counts} />}
      {data.values !== undefined && shape.length <= 2 && (
        <details open={data.size <= 16}>
          <summary>values</summary>
          <SmallTable values={data.values} />
        </details>
      )}
      {data.grad && (
        <div className="grad">
          <div className="muted">gradient</div>
          <StatsTable s={data.grad.stats} />
        </div>
      )}
    </div>
  );
}
