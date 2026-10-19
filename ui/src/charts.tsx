import { useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { fmtNum } from "./records";

export function useWidth(): [React.RefObject<HTMLDivElement>, number] {
  const ref = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(800);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const o = new ResizeObserver(([e]) => setW(Math.max(200, Math.floor(e.contentRect.width))));
    o.observe(el);
    return () => o.disconnect();
  }, []);
  return [ref, w];
}

/** Round axis top: 1, 2, 2.5 or 5 times a power of ten. */
export function niceMax(v: number): number {
  if (!(v > 0)) return 1;
  const p = 10 ** Math.floor(Math.log10(v));
  return ([1, 2, 2.5, 5, 10].find((m) => m * p >= v * 0.9999) ?? 10) * p;
}

export interface Slot { key: string; value: number | null; part?: number; tip: ReactNode; label: string }

/**
 * One slot per commit, oldest on the left. `columns` draws amounts from zero, with `part` (breaking
 * changes) as the lower segment; `line` draws a level. Slots without data stay visibly empty.
 */
export function Strip({ slots, kind, height = 92, selected, base, onPick, title }: {
  slots: Slot[]; kind: "columns" | "line"; height?: number; selected?: string; base?: string; onPick: (key: string) => void; title: string;
}) {
  const [ref, w] = useWidth();
  const [hover, setHover] = useState<number | null>(null);
  const L = 40, T = 8, H = height - T - 4;
  const vals = slots.flatMap((s) => (s.value === null ? [] : [s.value]));
  const lo = kind === "line" && vals.length ? Math.min(...vals) : 0;
  const rawHi = Math.max(...vals, 0);
  // A level is about its change, so its axis need not start at zero; the axis labels say where it starts.
  const flat = kind === "line" && rawHi === lo;
  const min = kind === "line" && !flat ? lo : 0, max = kind === "line" && !flat ? rawHi : niceMax(rawHi);
  const step = (w - L) / Math.max(1, slots.length);
  const x = (i: number) => L + step * (i + 0.5);
  const y = (v: number) => T + H - ((v - min) / (max - min || 1)) * H;
  const bw = Math.min(24, Math.max(1, step - 2));
  const top = (cx: number, v: number, from = 0) => {
    const y0 = y(from), y1 = Math.min(y(v), y0 - 1), r = Math.min(4, bw / 2, y0 - y1);
    return `M${cx - bw / 2},${y0}V${y1 + r}q0,${-r} ${r},${-r}h${bw - 2 * r}q${r},0 ${r},${r}V${y0}z`;
  };
  let path = "", pen = false;
  slots.forEach((s, i) => { if (s.value === null) { pen = false; return; } path += `${pen ? "L" : "M"}${x(i)},${y(s.value)}`; pen = true; });
  const h = hover !== null ? slots[hover] : null;
  return (
    <div className="strip" ref={ref} onPointerLeave={() => setHover(null)}>
      <svg width={w} height={height} role="img" aria-label={`${title}. The commit list below has the same numbers.`}>
        {[min, max].map((v) => <g key={v}><line className="grid" x1={L} x2={w} y1={y(v)} y2={y(v)} /><text className="tick" x={L - 6} y={y(v)} dy="0.32em" textAnchor="end">{fmtNum(v)}</text></g>)}
        {slots.map((s, i) => (s.key === selected || s.key === base) && <rect key={s.key} className={s.key === selected ? "sel" : "sel base"} x={x(i) - Math.max(step, 3) / 2} y={0} width={Math.max(step, 3)} height={height} />)}
        {hover !== null && <line className="cross" x1={x(hover)} x2={x(hover)} y1={T} y2={T + H} />}
        {kind === "columns" ? slots.map((s, i) => s.value === null
          ? <line key={s.key} className="gap" x1={x(i) - bw / 2} x2={x(i) + bw / 2} y1={T + H - 3} y2={T + H - 3} />
          : s.value > 0 && <g key={s.key}><path className="bar" d={top(x(i), s.value)} />{!!s.part && <rect className="part" x={x(i) - bw / 2} width={bw} y={y(s.part)} height={y(0) - y(s.part)} />}{!!s.part && s.part < s.value && <rect className="slit" x={x(i) - bw / 2} width={bw} y={y(s.part) - 1} height={1.5} />}</g>)
          : <><path className="line" d={path} />{vals.length > 0 && slots.map((s, i) => s.value !== null && (i === hover || s.key === selected || vals.length === 1) && <circle key={s.key} className="dot" cx={x(i)} cy={y(s.value)} r={4} />)}</>}
        {slots.map((s, i) => <rect key={s.key} className="hit" x={x(i) - step / 2} y={0} width={step} height={height} onPointerMove={() => setHover(i)} onClick={() => onPick(s.key)} />)}
      </svg>
      {h && <div className="tip" style={x(hover!) > w / 2 ? { right: w - x(hover!) + 10 } : { left: x(hover!) + 10 }}>{h.tip}</div>}
    </div>
  );
}

export interface BarRow { label: string; value: number | null; lo?: number | null; hi?: number | null; note?: string }

/** Horizontal bars on one zero-based axis, with intervals when the data carries them. */
export function Bars({ rows, unit, title }: { rows: BarRow[]; unit?: string; title: string }) {
  const max = niceMax(Math.max(...rows.map((r) => Math.max(r.value ?? 0, r.hi ?? 0)), 0));
  const top = unit === "share" ? Math.max(1, max > 1 ? max : 1) : max;
  const pct = (v: number) => `${Math.max(0, Math.min(1, v / top)) * 100}%`;
  return (
    <div className="bars" role="table" aria-label={title}>
      {rows.map((r, i) => (
        <div key={i} role="row" className="bar-row" tabIndex={0}>
          <span role="rowheader" className="bar-label">{r.label}</span>
          <span role="cell" className="bar-plot">
            {r.value === null ? <span className="dim">no value</span> : <>
              <i className="fill" style={{ width: pct(r.value) }} />
              {r.lo != null && r.hi != null && <i className="whisk" style={{ left: pct(r.lo), width: `calc(${pct(r.hi)} - ${pct(r.lo)})` }} />}
              <b style={{ left: `calc(${pct(Math.max(r.value, r.hi ?? 0))} + 8px)` }}>{fmtNum(r.value)}</b>
            </>}
          </span>
          <span className="bar-tip">{r.lo != null && r.hi != null ? `Interval ${fmtNum(r.lo)} to ${fmtNum(r.hi)}. ` : ""}{r.note}</span>
        </div>
      ))}
      <div className="bar-axis" aria-hidden="true"><span>0</span><span>{fmtNum(top)}</span></div>
    </div>
  );
}
