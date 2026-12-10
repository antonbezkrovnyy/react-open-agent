import { useState } from "react";
import { MessageSquare, Send, X } from "lucide-react";
import { get } from "../api";
import { Loading } from "../ui";
import EntityText from "./EntityText";
import type { ComponentWork } from "../types";

type Message = { role: "user" | "advisor"; text: string };

export default function AdvisorChat({ raw, work, onInsert, onWork, onDraft }: { raw: string; work: unknown; onInsert: (name: string) => void; onWork: (work: ComponentWork) => void; onDraft: (draftId: string) => void }) {
  const [open, setOpen] = useState(false);
  const [input, setInput] = useState("");
  const [messages, setMessages] = useState<Message[]>([]);
  const [busy, setBusy] = useState(false);

  async function send() {
    if (!input.trim() || busy) return;
    const question = input.trim();
    setInput("");
    setMessages((current) => [...current, { role: "user", text: question }]);
    setBusy(true);
    try {
      const result = await get<{ ok: boolean; text?: string; error?: string; work?: ComponentWork; draft?: { draft_id?: string } }>("/api/advisor/chat", {
        method: "POST",
        body: JSON.stringify({ message: question, raw, work }),
      });
      if (result.ok && result.work) onWork(result.work);
      if (result.ok && result.draft?.draft_id) onDraft(result.draft.draft_id);
      setMessages((current) => [...current, { role: "advisor", text: result.ok ? result.text ?? "Нет ответа" : result.error ?? "Консультант недоступен" }]);
    } catch (reason) {
      setMessages((current) => [...current, { role: "advisor", text: reason instanceof Error ? reason.message : String(reason) }]);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="advisor-shell">
      {open && <section className="advisor-panel" aria-label="Консультант по парсеру">
        <div className="advisor-header"><div><strong>Консультант</strong><span>Текущая рабочая копия, Registry и документация</span></div><button className="icon-button" onClick={() => setOpen(false)} aria-label="Скрыть консультанта"><X size={17} /></button></div>
        <div className="advisor-messages">
          {!messages.length && <div className="advisor-empty">Спросите, что переиспользовать, почему не совпадает pattern или что нужно проверить в документации.</div>}
          {messages.map((message, index) => <div className={`advisor-message advisor-message-${message.role}`} key={index}><small>{message.role === "user" ? "Вы" : "Консультант"}</small>{message.role === "advisor" ? <EntityText text={message.text} onInsert={onInsert} /> : <p>{message.text}</p>}</div>)}
          {busy && <Loading label="Консультант проверяет данные…" />}
        </div>
        <form className="advisor-input" onSubmit={(event) => { event.preventDefault(); void send(); }}><textarea value={input} onChange={(event) => setInput(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); event.currentTarget.form?.requestSubmit(); } }} placeholder="Вопрос о текущем parser…" rows={2} /><button className="button button-primary" type="submit" disabled={busy || !input.trim()} aria-label="Отправить вопрос"><Send size={16} /></button></form>
      </section>}
      <button className="advisor-toggle" onClick={() => setOpen(!open)} aria-label={open ? "Закрыть консультанта" : "Открыть консультанта"}><MessageSquare size={20} /><span>Консультант</span></button>
    </div>
  );
}
