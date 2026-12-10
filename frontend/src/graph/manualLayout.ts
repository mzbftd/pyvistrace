import { createElement, useCallback, useEffect, useState } from "react";
import { Panel, useReactFlow, type NodeChange } from "@xyflow/react";

type Positions = Record<string, { x: number; y: number }>;

const PREFIX = "pyvistrace:layout:";

function load(key: string | null): Positions {
  if (!key) return {};
  try {
    return JSON.parse(localStorage.getItem(PREFIX + key) ?? "{}") as Positions;
  } catch {
    return {};
  }
}

function save(key: string, pos: Positions) {
  try {
    if (Object.keys(pos).length) localStorage.setItem(PREFIX + key, JSON.stringify(pos));
    else localStorage.removeItem(PREFIX + key);
  } catch {
    /* storage full or disabled: positions just won't persist */
  }
}

/**
 * Node positions the user dragged by hand, layered over the automatic layout
 * and remembered per view (`key`) in localStorage.
 */
export function useManualLayout(key: string | null) {
  const [manual, setManual] = useState<Positions>(() => load(key));

  useEffect(() => {
    setManual(load(key));
  }, [key]);

  const onNodesChange = useCallback((changes: NodeChange[]) => {
    const moved = changes.filter((c) => c.type === "position" && c.position);
    if (!moved.length) return;
    setManual((m) => {
      const next = { ...m };
      for (const c of moved) if (c.type === "position" && c.position) next[c.id] = c.position;
      return next;
    });
  }, []);

  const onNodeDragStop = useCallback(() => {
    if (key) setManual((m) => (save(key, m), m));
  }, [key]);

  const reset = useCallback(() => {
    if (key) save(key, {});
    setManual({});
  }, [key]);

  const place = useCallback(
    (id: string, auto: { x: number; y: number } | undefined) => manual[id] ?? auto ?? { x: 0, y: 0 },
    [manual],
  );

  const isManual = useCallback((id: string) => id in manual, [manual]);

  return { place, isManual, onNodesChange, onNodeDragStop, reset, hasManual: Object.keys(manual).length > 0 };
}

/** "Auto layout" button; render it inside <ReactFlow> so it can re-fit the view. */
export function ResetLayoutButton({ visible, reset }: { visible: boolean; reset: () => void }) {
  const { fitView } = useReactFlow();
  if (!visible) return null;
  return createElement(
    Panel,
    { position: "top-right" },
    createElement(
      "button",
      {
        className: "relayout",
        title: "discard dragged positions",
        onClick: () => {
          reset();
          setTimeout(() => fitView({ padding: 0.15, duration: 250 }), 30);
        },
      },
      "Auto layout",
    ),
  );
}