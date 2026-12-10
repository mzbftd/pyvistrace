import { useState } from "react";
import { fmtNum } from "../format";

const SERIES = "#338ced"; // single series: blue on the dark surface
const W = 320;

/** Histogram of value distribution. One series, so no legend. */
export function Histogram({ edges, counts, title = "Distribution of values" }: { edges: number[]; counts: number[]; title?: string }) {
  const [hover, setHover] = useState<number | null>(null);
  const H = 96, top = 6, bottom = 18;
  const max = Math.max(...counts, 1);
  const n = counts.length;
  const gap = n > 1 ? 2 : 0;
  const bw = (W - gap * (n - 1)) / n;
  const plotH = H - top - bottom;
  return (
    <figure className="chart">
      <figcaption>{title}</figcaption>
      <div className="chart-box">
        <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={title} onMouseLeave={() => setHover(null)}>
          <line x1={0} x2={W} y1={top + plotH} y2={top + plotH} className="axis" />
          {counts.map((c, i) => {
            const h = c === 0 ? 0 : Math.max(1.5, (c / max) * plotH);
            const x = i * (bw + gap);
            const y = top + plotH - h;
            const r = Math.min(4, bw / 2, h);
            return (
              <g key={i}>
                {h > 0 && (
                  <path
                    d={`M${x},${top + plotH} V${y + r} Q${x},${y} ${x + r},${y} H${x + bw - r} Q${x + bw},${y} ${x + bw},${y + r} V${top + plotH} Z`}
                    fill={SERIES}
                    opacity={hover === null || hover === i ? 1 : 0.45}
                  />
                )}
                <rect x={x} y={top} width={bw + gap} height={plotH} fill="transparent" onMouseEnter={() => setHover(i)} />
              </g>
            );
          })}
          <text x={0} y={H - 4} className="tick">{fmtNum(edges[0], 3)}</text>
          <text x={W} y={H - 4} className="tick" textAnchor="end">{fmtNum(edges[edges.length - 1], 3)}</text>
        </svg>
        {hover !== null && (
          <div className="tooltip" style={{ left: `${((hover + 0.5) / n) * 100}%` }}>
            <div>{fmtNum(edges[hover], 4)} … {fmtNum(edges[hover + 1], 4)}</div>
            <b>{counts[hover].toLocaleString()}</b> values
          </div>
        )}
      </div>
    </figure>
  );
}

/** 1-D values as a line, with crosshair read-out. */
export function LinePlot({ values, xStep, title = "Values by index" }: { values: (number | null)[]; xStep: number; title?: string }) {
  const [hover, setHover] = useState<number | null>(null);
  const H = 110, top = 8, bottom = 18;
  const finite = values.filter((v): v is number => v !== null);
  if (!finite.length) return null;
  let lo = Math.min(...finite), hi = Math.max(...finite);
  if (lo === hi) { lo -= 1; hi += 1; }
  // value labels sit in a left margin, never on top of the line
  const hiLabel = fmtNum(hi, 3), loLabel = fmtNum(lo, 3);
  const left = Math.max(hiLabel.length, loLabel.length) * 6 + 8;
  const plotH = H - top - bottom;
  const n = values.length;
  const xs = (i: number) => left + (n === 1 ? W / 2 : (i / (n - 1)) * (W - left));
  const ys = (v: number) => top + plotH - ((v - lo) / (hi - lo)) * plotH;
  let d = "";
  let pen = false;
  values.forEach((v, i) => {
    if (v === null) { pen = false; return; }
    d += `${pen ? "L" : "M"}${xs(i).toFixed(1)},${ys(v).toFixed(1)}`;
    pen = true;
  });
  const zeroY = lo < 0 && hi > 0 ? ys(0) : null;
  const onMove = (e: React.MouseEvent<SVGSVGElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const fx = ((e.clientX - rect.left) / rect.width) * W;
    setHover(Math.max(0, Math.min(n - 1, Math.round(((fx - left) / (W - left)) * (n - 1)))));
  };
  const hv = hover !== null ? values[hover] : null;
  return (
    <figure className="chart">
      <figcaption>{title}</figcaption>
      <div className="chart-box">
        <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={title} onMouseMove={onMove} onMouseLeave={() => setHover(null)}>
          {zeroY !== null && <line x1={left} x2={W} y1={zeroY} y2={zeroY} className="grid" />}
          <line x1={left} x2={W} y1={top + plotH} y2={top + plotH} className="axis" />
          <path d={d} fill="none" stroke={SERIES} strokeWidth={2} strokeLinejoin="round" vectorEffect="non-scaling-stroke" />
          {hover !== null && (
            <>
              <line x1={xs(hover)} x2={xs(hover)} y1={top} y2={top + plotH} className="crosshair" />
              {hv !== null && <circle cx={xs(hover)} cy={ys(hv)} r={4} fill={SERIES} stroke="#16181d" strokeWidth={2} />}
            </>
          )}
          <text x={left} y={H - 4} className="tick">0</text>
          <text x={W} y={H - 4} className="tick" textAnchor="end">{Math.round((n - 1) * xStep).toLocaleString()}</text>
          <text x={left - 5} y={top + 7} className="tick" textAnchor="end">{hiLabel}</text>
          <text x={left - 5} y={top + plotH} className="tick" textAnchor="end">{loLabel}</text>
        </svg>
        {hover !== null && (
          <div className="tooltip" style={{ left: `${(xs(hover) / W) * 100}%` }}>
            [{Math.round(hover * xStep).toLocaleString()}] <b>{hv === null ? "NaN" : fmtNum(hv, 5)}</b>
          </div>
        )}
      </div>
    </figure>
  );
}

const CMAP_CSS: Record<string, string> = {
  viridis: "linear-gradient(90deg,#440154,#472c7a,#3b518b,#2c718e,#21908d,#27ad81,#5cc863,#aadc32,#fde725)",
  gray: "linear-gradient(90deg,#000,#fff)",
  diverging: "linear-gradient(90deg,#2166ac,#67a9cf,#f7f7f7,#ef8a62,#b2182b)",
  magma: "linear-gradient(90deg,#000004,#51127c,#b73779,#fc8961,#fcfdbf)",
};

export function ColorBar({ cmap, vmin, vmax }: { cmap: string; vmin: number; vmax: number }) {
  return (
    <div className="colorbar">
      <span>{fmtNum(vmin, 3)}</span>
      <div className="colorbar-ramp" style={{ background: CMAP_CSS[cmap] ?? CMAP_CSS.viridis }} />
      <span>{fmtNum(vmax, 3)}</span>
    </div>
  );
}
