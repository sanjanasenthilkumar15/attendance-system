import React, { useEffect, useRef, useState } from 'react';
import { X, Send, MessageSquare } from 'lucide-react';
import { API_ORIGIN } from './ui';

const SUGGESTIONS = [
  'How many high-severity events?',
  'What are the top risks right now?',
  'Are any fires getting worse?',
  'Which data sources are live?',
];

export default function Chatbot() {
  const [open, setOpen] = useState(false);
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState('');
  const [busy, setBusy] = useState(false);
  const scrollRef = useRef(null);

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: 'smooth' });
  }, [messages, busy]);

  const send = async (text) => {
    const q = (text ?? input).trim();
    if (!q || busy) return;
    setInput('');
    const next = [...messages, { role: 'user', text: q }];
    setMessages(next);
    setBusy(true);
    try {
      const res = await fetch(`${API_ORIGIN}/api/ask`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ question: q, history: next.slice(-6) }),
      });
      const json = await res.json();
      setMessages((m) => [...m, { role: 'assistant', text: json.text || 'No answer.', source: json.source }]);
    } catch {
      setMessages((m) => [...m, { role: 'assistant', text: 'Could not reach the API.', source: 'error' }]);
    } finally {
      setBusy(false);
    }
  };

  if (!open) {
    return (
      <button
        onClick={() => setOpen(true)}
        className="self-end flex items-center gap-2 border border-amber-2 bg-panel px-3 py-2 text-[12px] font-medium text-amber hover:bg-panel-2"
      >
        <MessageSquare className="h-3.5 w-3.5" /> Ask Pyro
      </button>
    );
  }

  return (
    <div className="flex h-[440px] w-[320px] max-w-[calc(100vw-2rem)] flex-col border border-line bg-panel">
      <div className="flex items-center justify-between border-b border-line px-3 py-2">
        <span className="flex items-center gap-2 text-[12px] font-semibold text-ink">
          Pyro <span className="tele text-[9.5px] text-ink-3 font-normal">data-grounded assistant</span>
        </span>
        <button onClick={() => setOpen(false)} className="text-ink-3 hover:text-ink">
          <X className="h-3.5 w-3.5" />
        </button>
      </div>

      <div ref={scrollRef} className="flex-1 space-y-2.5 overflow-y-auto p-3 custom-scrollbar">
        {messages.length === 0 && (
          <div className="space-y-1.5">
            <p className="text-[11px] text-ink-3">Ask about current detections, risk, trends or data sources.</p>
            {SUGGESTIONS.map((s) => (
              <button
                key={s}
                onClick={() => send(s)}
                className="block w-full border border-line bg-panel-2 px-2.5 py-1.5 text-left text-[11px] text-ink-2 hover:border-amber-2 hover:text-ink"
              >
                {s}
              </button>
            ))}
          </div>
        )}
        {messages.map((m, i) => (
          <div key={i} className={`flex ${m.role === 'user' ? 'justify-end' : 'justify-start'}`}>
            <div
              className={`max-w-[86%] px-2.5 py-1.5 text-[11.5px] leading-snug border ${
                m.role === 'user'
                  ? 'border-amber-2 bg-amber/10 text-ink'
                  : 'border-line bg-panel-2 text-ink-2'
              }`}
            >
              {m.text}
              {m.role === 'assistant' && m.source && (
                <div className="mt-1 tele text-[9px] text-ink-3">
                  {m.source === 'gemini' ? 'gemini' : m.source === 'rules' ? 'rule-based (LLM offline)' : m.source}
                </div>
              )}
            </div>
          </div>
        ))}
        {busy && (
          <div className="flex justify-start">
            <div className="border border-line bg-panel-2 px-2.5 py-1.5">
              <span className="inline-flex gap-1">
                <span className="h-1 w-1 rounded-full bg-ink-3 animate-bounce [animation-delay:-0.3s]" />
                <span className="h-1 w-1 rounded-full bg-ink-3 animate-bounce [animation-delay:-0.15s]" />
                <span className="h-1 w-1 rounded-full bg-ink-3 animate-bounce" />
              </span>
            </div>
          </div>
        )}
      </div>

      <form
        onSubmit={(e) => { e.preventDefault(); send(); }}
        className="flex items-center gap-2 border-t border-line p-2"
      >
        <input
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="Ask about the monitoring picture"
          className="flex-1 bg-panel-2 border border-line px-2.5 py-1.5 text-[11.5px] text-ink outline-none placeholder:text-ink-3 focus:border-amber-2"
        />
        <button
          type="submit"
          disabled={busy || !input.trim()}
          className="border border-amber-2 bg-amber text-bg p-1.5 disabled:opacity-40"
        >
          <Send className="h-3.5 w-3.5" />
        </button>
      </form>
    </div>
  );
}
