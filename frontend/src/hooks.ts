import { useEffect, useState } from "react";
import { api, type Call, type StepsResponse, type ValueSummary } from "./api";

/** Load something async; re-runs when deps change. */
export function useAsync<T>(fn: () => Promise<T> | null, deps: unknown[]): { data: T | null; error: string | null; loading: boolean } {
  const [state, setState] = useState<{ data: T | null; error: string | null; loading: boolean }>({ data: null, error: null, loading: false });
  useEffect(() => {
    const p = fn();
    if (!p) {
      setState({ data: null, error: null, loading: false });
      return;
    }
    let cancelled = false;
    setState((s) => ({ data: s.data, error: null, loading: true }));
    p.then((data) => !cancelled && setState({ data, error: null, loading: false })).catch(
      (e) => !cancelled && setState({ data: null, error: String(e?.message ?? e), loading: false }),
    );
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  return state;
}

const stepsCache = new Map<number, Promise<StepsResponse>>();
const callCache = new Map<number, Promise<Call>>();

export function loadSteps(id: number) {
  let p = stepsCache.get(id);
  if (!p) {
    p = api.steps(id);
    p.catch(() => stepsCache.delete(id));
    stepsCache.set(id, p);
  }
  return p;
}

export function loadCall(id: number) {
  let p = callCache.get(id);
  if (!p) {
    p = api.call(id);
    p.catch(() => callCache.delete(id));
    callCache.set(id, p);
  }
  return p;
}

export const useSteps = (id: number | null) => useAsync(() => (id === null ? null : loadSteps(id)), [id]);
export const useCall = (id: number | null) => useAsync(() => (id === null ? null : loadCall(id)), [id]);

export interface LocalVar {
  name: string;
  value: ValueSummary | null;
  changedAt: number; // step index of the last change
}

/**
 * Locals after step `idx`, folding argument values and each step's changes.
 * Steps hold the locals a line changed, so "after step i" includes step i.
 */
export function localsAt(call: Call | null, steps: StepsResponse | null, idx: number): LocalVar[] {
  const m = new Map<string, LocalVar>();
  for (const a of call?.args ?? []) m.set(a.name, { name: a.name, value: a.value, changedAt: -1 });
  if (steps) {
    for (let i = 0; i <= idx && i < steps.steps.length; i++) {
      for (const c of steps.steps[i].changes) {
        if (c.value === null) m.delete(c.name);
        else m.set(c.name, { name: c.name, value: c.value, changedAt: i });
      }
    }
  }
  return [...m.values()];
}

/** Child calls made while executing step `idx`. */
export function childrenAtStep(steps: StepsResponse, idx: number) {
  const s = steps.steps[idx];
  if (!s) return [];
  const next = steps.steps[idx + 1]?.seq ?? Infinity;
  return steps.children.filter((c) => c.seq_start > s.seq && c.seq_start < next);
}
