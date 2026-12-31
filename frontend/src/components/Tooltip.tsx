import { cloneElement, useEffect, useId, useRef, useState, type ReactElement } from "react";
import { createPortal } from "react-dom";

export function Tooltip({ text, children, block = false, focusable = false }: {
  text: string; children: ReactElement<{ "aria-describedby"?: string }>; block?: boolean; focusable?: boolean;
}) {
  const id = useId();
  const anchor = useRef<HTMLSpanElement>(null);
  const [position, setPosition] = useState<{ left: number; top: number } | null>(null);
  const show = () => {
    const rect = anchor.current?.getBoundingClientRect();
    if (!rect) return;
    const width = Math.min(260, window.innerWidth - 24);
    setPosition({ left: Math.max(12, Math.min(rect.left, window.innerWidth - width - 12)),
      top: rect.bottom + 70 < window.innerHeight ? rect.bottom + 6 : Math.max(12, rect.top - 70) });
  };
  const open = position !== null;
  useEffect(() => {
    if (!open) return;
    const hide = () => setPosition(null);
    window.addEventListener("scroll", hide, true);
    window.addEventListener("resize", hide);
    return () => { window.removeEventListener("scroll", hide, true); window.removeEventListener("resize", hide); };
  }, [open]);
  const describedBy = [children.props["aria-describedby"], id].filter(Boolean).join(" ");
  return <span ref={anchor} tabIndex={focusable ? 0 : undefined} aria-describedby={focusable ? id : undefined}
    className={`tooltip-anchor ${block ? "tooltip-block" : ""}`}
    onMouseEnter={show} onMouseLeave={() => { if (!anchor.current?.contains(document.activeElement)) setPosition(null); }}
    onFocus={show} onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) setPosition(null); }}
    onKeyDown={event => { if (event.key === "Escape") setPosition(null); }}>
    {cloneElement(children, { "aria-describedby": describedBy })}
    <span id={id} role="tooltip" className="sr-only">{text}</span>
    {position && createPortal(<span aria-hidden="true" className="control-tooltip" style={position}>{text}</span>, document.body)}
  </span>;
}
