import { useEffect, useState } from "react";
import { Database, X } from "lucide-react";
import { get } from "../api";
import type { ConnectionInfo } from "../types";
import { ErrorState, Loading } from "../ui";
import { useFocusTrap } from "../useFocusTrap";

export default function ConnectionDialog({ close }: { close: () => void }) {
  const trapRef = useFocusTrap<HTMLElement>(true, close);
  const [info, setInfo] = useState<ConnectionInfo | null>(null);
  const [databaseUrl, setDatabaseUrl] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    get<ConnectionInfo>("/api/connections")
      .then((result) => {
        setInfo(result);
        setDatabaseUrl(result.databases[0] ?? "");
      })
      .catch((reason) => setError(reason instanceof Error ? reason.message : String(reason)))
      .finally(() => setLoading(false));
  }, []);

  async function connect() {
    setBusy(true);
    setError(null);
    try {
      await get("/api/connections", { method: "POST", body: JSON.stringify({ database_url: databaseUrl }) });
      window.location.reload();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
      setBusy(false);
    }
  }

  return (
    <div className="drawer-overlay" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) close(); }}>
      <section ref={trapRef} tabIndex={-1} className="modal" role="dialog" aria-modal="true" aria-label="Подключение к базе данных">
        <div className="drawer-header">
          <div><div className="eyebrow">ПОДКЛЮЧЕНИЕ</div><h2>База данных Registry</h2></div>
          <button className="icon-button" onClick={close} aria-label="Закрыть"><X size={20} /></button>
        </div>
        <div className="modal-body">
          {loading && <Loading />}
          {info && (
              <>
                <p className="description">Текущее подключение: <code>{info.current}</code></p>
                <label className="form-field" htmlFor="database-preset">База из списка
                  <select id="database-preset" value={databaseUrl} onChange={(event) => setDatabaseUrl(event.target.value)}>
                    {info.databases.map((url) => <option key={url} value={url}>{url.split("/").at(-1)}</option>)}
                  </select>
                </label>
                <label className="form-field" htmlFor="database-url">Или полный Database URL
                  <input id="database-url" type="password" value={databaseUrl} onChange={(event) => setDatabaseUrl(event.target.value)} placeholder="postgresql+psycopg://user:password@host:5432/database" autoComplete="off" />
                </label>
                <p className="description">URL используется только в этом процессе и не записывается в отчёты или файлы.</p>
                {error && <div className="error-summary" role="alert">{error}</div>}
                <div className="editor-actions">
                  <button className="button button-primary" disabled={busy || !databaseUrl} onClick={connect}><Database size={16} /> Подключиться</button>
                  <button className="button button-secondary" onClick={close}>Отмена</button>
                </div>
              </>
            )}
          {error && !info && <ErrorState message={error} />}
        </div>
      </section>
    </div>
  );
}
