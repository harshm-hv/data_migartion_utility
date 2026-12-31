import { useEffect, useState, type ButtonHTMLAttributes, type ReactNode } from "react";
import { Tooltip } from "./Tooltip";
import { useImportWizard } from "../hooks/useImportWizard";

export function AppShell({ children }: { children: ReactNode }) {
  const { job, navigate, clearWizard } = useImportWizard();
  const [path, setPath] = useState(window.location.pathname);
  useEffect(() => {
    const onPop = () => setPath(window.location.pathname);
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);
  const go = (to: string) => { if (to === "/import" && job) clearWizard(); navigate(to); setPath(to.split("?")[0]); };
  const links = [{ label: "Dashboard", path: "/", icon: "◫" }, { label: "New import", path: "/import", icon: "＋" }, { label: "Import history", path: "/history", icon: "◷" }];
  return <div className="app-shell">
    <aside className="sidebar">
      <button className="brand" onClick={() => go("/")}><span className="brand-mark">N</span><span>Northstar<span className="brand-sub">DATA OPERATIONS</span></span></button>
      <div className="workspace-label">WORKSPACE</div>
      <nav className="main-nav">{links.map(item => <button key={item.path} className={`nav-link ${path === item.path ? "active" : ""}`} onClick={() => go(item.path)}><span className="nav-icon">{item.icon}</span>{item.label}{item.path === "/history" && <span className="nav-count">↗</span>}</button>)}</nav>
      <div className="sidebar-divider" />
      <div className="workspace-label">CURRENT WORKFLOW</div>
      <div className="side-job"><span className={`live-dot ${job ? "" : "muted"}`} />{job ? <><strong>{job.filename}</strong><span>{job.row_count.toLocaleString()} rows · {job.status.replaceAll("_", " ")}</span></> : <span>No active import</span>}</div>
      <div className="sidebar-footer"><div className="avatar">OP</div><span><strong>Operations</strong><small>Workspace admin</small></span><span className="more">···</span></div>
    </aside>
    <main className="main-area">
      <header className="topbar"><div className="breadcrumbs"><span>Workspace</span><i>/</i><strong>{path === "/history" ? "Import history" : path === "/" ? "Overview" : "New import"}</strong></div><div className="topbar-right"><span className="api-indicator"><i />API client ready</span><button className="icon-button" aria-label="Notifications">♧</button><div className="avatar small">OP</div></div></header>
      <div className="page-scroll">{children}</div>
    </main>
  </div>;
}

export function PageHeading({ eyebrow, title, subtitle, action }: { eyebrow: string; title: string; subtitle: string; action?: ReactNode }) {
  return <div className="page-heading"><div><div className="eyebrow">{eyebrow}</div><h1>{title}</h1><p>{subtitle}</p></div>{action && <div>{action}</div>}</div>;
}

export function StatusBadge({ status }: { status: string }) {
  const normalized = status.toLowerCase().replaceAll(" ", "_");
  const kind = ["partially_completed", "completed_with_errors"].includes(normalized) ? "warning"
    : ["failed", "error", "validation_failed"].includes(normalized) ? "danger"
    : ["completed", "created", "validated", "dry_run_completed"].includes(normalized) ? "success"
    : normalized === "running" ? "info" : "neutral";
  return <span className={`badge ${kind}`}><i />{status.replaceAll("_", " ")}</span>;
}

export function ErrorBanner({ children, onClose }: { children: ReactNode; onClose?: () => void }) {
  return <div className="error-banner"><span className="error-icon">!</span><div>{children}</div>{onClose && <button className="close-error" onClick={onClose} aria-label="Dismiss">×</button>}</div>;
}

export function LoadingOverlay({ label = "Loading" }: { label?: string }) {
  return <div className="loading-inline"><span className="spinner" />{label}…</div>;
}

export function EmptyState({ icon, title, detail, action }: { icon: string; title: string; detail: string; action?: ReactNode }) {
  return <div className="empty-state"><div className="empty-icon">{icon}</div><h3>{title}</h3><p>{detail}</p>{action}</div>;
}

export function Button({ children, variant = "primary", tip, ...props }: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "primary" | "secondary" | "ghost" | "danger"; tip?: string }) {
  const button = <button {...props} className={`button ${variant} ${props.className ?? ""}`}>{children}</button>;
  return tip ? <Tooltip text={tip} focusable={Boolean(props.disabled)}>{button}</Tooltip> : button;
}
