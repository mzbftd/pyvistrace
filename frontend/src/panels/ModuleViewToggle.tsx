import { useApp } from "../state";

/**
 * Structure / code-flow switch for modules that have both. Floats over the
 * graph in the structure view; sits in the toolbar in the code-flow view,
 * where the step controls take the top of the canvas.
 */
export function ModuleViewToggle({ floating = false }: { floating?: boolean }) {
  const { project, focus, codeView, setCodeView } = useApp();
  const n = project && focus ? project.nodes[focus] : null;
  if (!n || n.kind !== "module" || !n.children.some((c) => project!.nodes[c]?.kind !== "lambda")) return null;
  return (
    <div className={`view-toggle${floating ? " floating" : ""}`}>
      <button className={!codeView ? "on" : ""} onClick={() => setCodeView(false)} title="functions and classes of this module">
        Structure
      </button>
      <button className={codeView ? "on" : ""} onClick={() => setCodeView(true)} title="the module's top-level code, step by step">
        Code flow
      </button>
    </div>
  );
}
