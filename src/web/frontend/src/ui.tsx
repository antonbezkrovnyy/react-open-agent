import type { ReactNode } from "react";
import { AlertTriangle, CheckCircle2, Loader2, Search } from "lucide-react";

export function formatNumber(value: number | null | undefined) {
  return new Intl.NumberFormat("ru-RU").format(value ?? 0);
}

export function formatDuration(value: number | null | undefined) {
  if (value == null) return "—";
  if (value < 60) return `${value.toFixed(1)} с`;
  const minutes = Math.floor(value / 60);
  const seconds = Math.round(value % 60);
  return `${minutes} мин ${seconds} с`;
}

export function Badge({ children, tone }: { children: ReactNode; tone?: string }) {
  const text = String(children).toLowerCase();
  const resolved = tone || (
    /deny|denied|block|error|unknown/.test(text) ? "danger" :
      /permit|allow|covered|success|true|static/.test(text) ? "success" :
        /interval|composite|optional/.test(text) ? "violet" : "neutral"
  );
  return <span className={`badge badge-${resolved}`}>{children}</span>;
}

export function Panel({ children, className = "" }: { children: ReactNode; className?: string }) {
  return <section className={`panel ${className}`}>{children}</section>;
}

export function PageHeader({ eyebrow, title, description, actions }: {
  eyebrow?: string;
  title: string;
  description?: string;
  actions?: ReactNode;
}) {
  return (
    <header className="page-header">
      <div>
        {eyebrow && <div className="eyebrow">{eyebrow}</div>}
        <h1>{title}</h1>
        {description && <p>{description}</p>}
      </div>
      {actions && <div className="page-actions">{actions}</div>}
    </header>
  );
}

export function Stat({ label, value, hint, icon, onClick }: {
  label: string;
  value: ReactNode;
  hint?: string;
  icon?: ReactNode;
  onClick?: () => void;
}) {
  const content = <>
    {icon && <div className="stat-icon">{icon}</div>}
    <div>
      <div className="stat-value">{value}</div>
      <div className="stat-label">{label}</div>
      {hint && <div className="stat-hint">{hint}</div>}
    </div>
  </>;
  if (onClick) return <button className="stat stat-clickable" onClick={onClick} aria-label={`${label}: ${String(value)}. Перейти к разделу`}>{content}</button>;
  return <div className="stat">{content}</div>;
}

export function Loading({ label = "Загружаем данные…" }: { label?: string }) {
  return <div className="state"><Loader2 className="spin" size={22} /><span>{label}</span></div>;
}

export function ErrorState({ message, retry }: { message: string; retry?: () => void }) {
  return (
    <div className="state state-error">
      <AlertTriangle size={22} />
      <div><strong>Не удалось получить данные</strong><p>{message}</p></div>
      {retry && <button className="button button-secondary" onClick={retry}>Повторить</button>}
    </div>
  );
}

export function Empty({ children = "Ничего не найдено" }: { children?: ReactNode }) {
  return <div className="state"><CheckCircle2 size={22} /><span>{children}</span></div>;
}

export function SearchBox({ value, onChange, placeholder = "Поиск", onSubmit }: {
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  onSubmit?: () => void;
}) {
  return (
    <label className="search-box">
      <Search size={17} />
      <input
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter" && onSubmit) onSubmit();
        }}
        placeholder={placeholder}
        aria-label={placeholder}
      />
    </label>
  );
}

export function Field({ label, value, wide = false }: { label: string; value: ReactNode; wide?: boolean }) {
  return (
    <div className={wide ? "field field-wide" : "field"}>
      <dt>{label}</dt>
      <dd>{value ?? "—"}</dd>
    </div>
  );
}

export function CodeBlock({ children }: { children: ReactNode }) {
  return <pre className="code-block">{children}</pre>;
}

export function sourceLabel(source: unknown): string {
  if (typeof source === "string") return source;
  if (source && typeof source === "object" && "layer" in source && "path" in source) {
    const value = source as { layer: string; path: string };
    return `${value.layer}${value.path}`;
  }
  return String(source ?? "—");
}
