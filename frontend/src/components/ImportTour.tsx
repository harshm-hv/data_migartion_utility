import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { IMPORT_TOUR } from "../utils/importTour";

export function ImportTour({ onClose }: { onClose: () => void }) {
  const [index, setIndex] = useState(0);
  const [rect, setRect] = useState<DOMRect | null>(null);
  const [viewport, setViewport] = useState({ width: window.innerWidth, height: window.innerHeight });
  const dialog = useRef<HTMLDivElement>(null);
  const closeRef = useRef(onClose);
  useEffect(() => { closeRef.current = onClose; }, [onClose]);
  const item = IMPORT_TOUR[index];

  useLayoutEffect(() => {
    const target = document.querySelector<HTMLElement>(`[data-tour="${item.target}"]`)
      ?? document.querySelector<HTMLElement>(`[data-tour="${item.fallback}"]`);
    target?.scrollIntoView({ block: "nearest" });
    const measure = () => {
      setRect(target?.getBoundingClientRect() ?? null);
      setViewport({ width: window.innerWidth, height: window.innerHeight });
    };
    measure();
    window.addEventListener("resize", measure);
    window.addEventListener("scroll", measure, true);
    return () => {
      window.removeEventListener("resize", measure);
      window.removeEventListener("scroll", measure, true);
    };
  }, [item]);

  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    dialog.current?.focus();
    const keydown = (event: KeyboardEvent) => {
      if (event.key === "Escape") { event.preventDefault(); closeRef.current(); }
      if (event.key === "Tab" && dialog.current) {
        const buttons = Array.from(dialog.current.querySelectorAll<HTMLButtonElement>("button:not(:disabled)"));
        if (!buttons.length) return;
        const first = buttons[0], last = buttons[buttons.length - 1];
        if (event.shiftKey && (document.activeElement === first || document.activeElement === dialog.current)) {
          event.preventDefault(); last.focus();
        } else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
      }
    };
    document.addEventListener("keydown", keydown);
    return () => { document.removeEventListener("keydown", keydown); previous?.focus(); };
  }, []);

  const width = Math.min(340, viewport.width - 24);
  const left = rect && rect.right + width + 24 < viewport.width ? rect.right + 12
    : Math.max(12, Math.min(viewport.width - width - 12, rect?.left ?? (viewport.width - width) / 2));
  const top = rect && rect.right + width + 24 < viewport.width
    ? Math.max(12, Math.min(rect.top, viewport.height - 250))
    : Math.max(12, Math.min((rect?.bottom ?? viewport.height / 2) + 12, viewport.height - 250));
  return <div className={`tour-layer ${rect ? "" : "tour-fallback"}`}>
    {rect && <div className="tour-spotlight" style={{ left: rect.left - 4, top: rect.top - 4, width: rect.width + 8, height: rect.height + 8 }} />}
    <div className="tour-dialog" role="dialog" aria-modal="true" aria-labelledby="tour-title" tabIndex={-1} ref={dialog}
      style={{ left, top, width }}>
      <small>Guide · {index + 1} of {IMPORT_TOUR.length}</small>
      <h2 id="tour-title">{item.title}</h2><p>{item.text}</p>
      <div className="tour-actions">
        <button type="button" className="button ghost" onClick={onClose}>Skip tour</button>
        <button type="button" className="button secondary" disabled={index === 0} onClick={() => setIndex(index - 1)}>Back</button>
        <button type="button" className="button primary" onClick={() => index === IMPORT_TOUR.length - 1 ? onClose() : setIndex(index + 1)}>
          {index === IMPORT_TOUR.length - 1 ? "Finish" : "Next"}</button>
      </div>
    </div>
  </div>;
}
