import React, { useEffect, useRef, useState } from 'react';
import { MessageCircle, X, Send, Sparkles, Bot } from 'lucide-react';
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
        className="self-end flex items-center gap-2 rounded-full bg-blue-600 px-4 py-2.5 text-sm font-medium text-white shadow-2xl transition-transform hover:scale-105"
      >
        <MessageCircle className="h-4 w-4" /> Ask Pyro
      </button>
    );
  }

  return (
    <div className="flex h-[460px] w-[330px] max-w-[calc(100vw-2rem)] flex-col overflow-hidden rounded-xl glass-panel shadow-2xl">
      <div className="flex items-center justify-between border-b border-slate-600/40 px-3 py-2.5">
        <span className="flex items-center gap-2 text-sm font-bold text-white">
          <Bot className="h-4 w-4 text-blue-400" /> Pyro
          <span className="text-[10px] font-normal text-slate-400">data-grounded</span>
        </span>
        <button onClick={() => setOpen(false)} className="text-slate-400 hover:text-white">
          <X className="h-4 w-4" />
        </button>
      </div>

      <div ref={scrollRef} className="flex-1 space-y-2.5 overflow-y-auto p-3 custom-scrollbar">
        {messages.length === 0 && (
          <div className="space-y-2">
            <p className="text-xs text-slate-400">
              Ask about current detections, risk levels, trends, or data sources.
            </p>
            {SUGGESTIONS.map((s) => (
              <button
                key={s}
                onClick={() => send(s)}
                className="block w-full rounded-lg border border-slate-600/40 bg-slate-900/40 px-2.5 py-1.5 text-left text-xs text-slate-300 hover:border-blue-500/50 hover:bg-slate-800/60"
              >
                {s}
              </button>
            ))}
          </div>
        )}
        {messages.map((m, i) => (
          <div key={i} className={`flex ${m.role === 'user' ? 'justify-end' : 'justify-start'}`}>
            <div
              className={`max-w-[85%] rounded-xl px-3 py-2 text-xs leading-snug ${
                m.role === 'user'
                  ? 'bg-blue-600 text-white'
                  : 'bg-slate-800 text-slate-200 border border-slate-700'
              }`}
            >
              {m.text}
              {m.role === 'assistant' && m.source && (
                <span className="mt-1 flex items-center gap-1 text-[9px] text-slate-500">
                  <Sparkles className="h-2.5 w-2.5" />
                  {m.source === 'gemini' ? 'Gemini' : m.source === 'rules' ? 'rule-based (LLM offline)' : m.source}
                </span>
              )}
            </div>
          </div>
        ))}
        {busy && (
          <div className="flex justify-start">
            <div className="rounded-xl border border-slate-700 bg-slate-800 px-3 py-2 text-xs text-slate-400">
              <span className="inline-flex gap-1">
                <span className="h-1.5 w-1.5 animate-bounce rounded-full bg-slate-500 [animation-delay:-0.3s]" />
                <span className="h-1.5 w-1.5 animate-bounce rounded-full bg-slate-500 [animation-delay:-0.15s]" />
                <span className="h-1.5 w-1.5 animate-bounce rounded-full bg-slate-500" />
              </span>
            </div>
          </div>
        )}
      </div>

      <form
        onSubmit={(e) => { e.preventDefault(); send(); }}
        className="flex items-center gap-2 border-t border-slate-600/40 p-2.5"
      >
        <input
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="Ask about the monitoring picture…"
          className="flex-1 rounded-lg bg-slate-900/60 px-3 py-2 text-xs text-slate-200 outline-none placeholder:text-slate-500 focus:ring-1 focus:ring-blue-500"
        />
        <button
          type="submit"
          disabled={busy || !input.trim()}
          className="rounded-lg bg-blue-600 p-2 text-white disabled:opacity-40"
        >
          <Send className="h-4 w-4" />
        </button>
      </form>
    </div>
  );
}
