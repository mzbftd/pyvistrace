import { useEffect, useRef } from "react";

/** Drag handle that resizes a neighbouring panel. */
export function Splitter({ onDrag, vertical }: { onDrag: (delta: number) => void; vertical?: boolean }) {
  const last = useRef<number | null>(null);
  useEffect(() => {
    const move = (e: MouseEvent) => {
      if (last.current === null) return;
      const p = vertical ? e.clientY : e.clientX;
      onDrag(p - last.current);
      last.current = p;
    };
    const up = () => {
      last.current = null;
      document.body.classList.remove("dragging");
    };
    window.addEventListener("mousemove", move);
    window.addEventListener("mouseup", up);
    return () => {
      window.removeEventListener("mousemove", move);
      window.removeEventListener("mouseup", up);
    };
  }, [onDrag, vertical]);
  return (
    <div
      className={vertical ? "splitter-h" : "splitter-v"}
      onMouseDown={(e) => {
        last.current = vertical ? e.clientY : e.clientX;
        document.body.classList.add("dragging");
      }}
    />
  );
}
