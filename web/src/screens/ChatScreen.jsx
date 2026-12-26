import React, { useEffect, useRef, useState } from 'react';
import { api, streamMessage } from '../api.js';
import { buildAlert, checkText } from '../safety/index.js';

export function ChatScreen({ user, onAlert, onOpenExercise }) {
  const [convs, setConvs] = useState([]);
  const [activeId, setActiveId] = useState(null);
  const [messages, setMessages] = useState([]);
  const [summary, setSummary] = useState(null);
  const [rec, setRec] = useState(null);
  const [latestAnalysis, setLatestAnalysis] = useState(null);
  const [input, setInput] = useState('');
  const [provider, setProvider] = useState('auto');
  const [streaming, setStreaming] = useState(false);
  const [err, setErr] = useState('');
  const [fbMsg, setFbMsg] = useState('');
  const endRef = useRef(null);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages]);

  async function loadList() {
    if (!user) return;
    try {
      const data = await api('/api/v2/conversations');
      setConvs(data.conversations || []);
      if (!activeId && data.conversations?.length) openConv(data.conversations[0].conversation_id);
    } catch (ex) {
      setErr(ex.message);
    }
  }

  useEffect(() => { loadList(); }, [user]);

  async function openConv(id) {
    // Switching away mid-reply would leave the in-flight stream's callbacks writing into
    // `messages`/`rec`/etc. for a conversation the user has already left (and could attribute a
    // safety alert to the wrong chat); the buttons that call this are disabled while streaming,
    // this is a second guard in case something else calls it.
    if (streaming) return;
    setActiveId(id);
    setErr('');
    try {
      const data = await api(`/api/v2/conversations/${id}`);
      setMessages(data.messages || []);
      setSummary(data.summary || null);
      const lastBot = [...(data.messages || [])].reverse().find((m) => m.sender === 'assistant');
      setRec(lastBot?.metadata?.recommendation || null);
      setLatestAnalysis(lastBot?.metadata?.analysis || null);
    } catch (ex) {
      setErr(ex.message);
    }
  }

  async function newConv() {
    if (streaming) return;
    setErr('');
    try {
      const data = await api('/api/v2/conversations', { method: 'POST', body: JSON.stringify({ title: 'New conversation' }) });
      setActiveId(data.conversation_id);
      setMessages([]);
      setSummary(null);
      setRec(null);
      setLatestAnalysis(null);
      loadList();
    } catch (ex) {
      setErr(ex.message);
    }
  }

  async function send(e) {
    e.preventDefault();
    const text = input.trim();
    if (!text || streaming) return;
    setErr('');
    setFbMsg('');

    // Offline client-side deterministic safety check runs immediately
    const localSafety = checkText(text);
    if (localSafety.detected) {
      const localAlert = buildAlert(localSafety);
      if (localAlert) onAlert(localAlert);
    }

    let cid = activeId;
    if (!cid) {
      try {
        const created = await api('/api/v2/conversations', { method: 'POST', body: JSON.stringify({ title: text.slice(0, 60) }) });
        cid = created.conversation_id;
        setActiveId(cid);
      } catch (ex) {
        setErr(ex.message);
        return;
      }
    }

    setInput('');
    setStreaming(true);
    // A random id rather than Date.now(): two messages sent within the same millisecond would
    // otherwise get identical temporary ids and the update-by-id calls below could target the
    // wrong bubble. The send button is also disabled while streaming, so this is a second guard.
    const uid = () => (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2)}`);
    const tempUser = { message_id: `u-${uid()}`, sender: 'user', content: text };
    const botId = `b-${uid()}`;
    setMessages((prev) => [...prev, tempUser, { message_id: botId, sender: 'assistant', content: '', provider: '…' }]);

    try {
      await streamMessage(cid, { message: text, provider }, (ev) => {
        if (ev.type === 'meta') {
          if (ev.safety?.alert && ev.safety.level !== 'SAFE') onAlert(ev.safety.alert);
          setRec(ev.recommendation || null);
          setLatestAnalysis(ev.analysis || null);
        } else if (ev.type === 'delta') {
          setMessages((prev) => prev.map((m) => (m.message_id === botId ? { ...m, content: m.content + ev.delta, provider: ev.provider } : m)));
        } else if (ev.type === 'replace') {
          setMessages((prev) => prev.map((m) => (m.message_id === botId ? { ...m, content: ev.content, provider: 'rules' } : m)));
        } else if (ev.type === 'done') {
          setMessages((prev) => prev.map((m) => (m.message_id === botId ? { ...m, provider: ev.provider, model: ev.model } : m)));
          setSummary(ev.summary || null);
        }
      });
      loadList();
    } catch (ex) {
      setErr(ex.message);
      setMessages((prev) => prev.filter((m) => m.message_id !== botId));
    } finally {
      setStreaming(false);
    }
  }

  async function sendFeedback(helpfulness) {
    if (!rec?.intervention && !rec?.resource) return;
    try {
      await api('/api/v2/support/feedback', {
        method: 'POST',
        body: JSON.stringify({
          intervention_id: rec.intervention?.intervention_id || null,
          resource_id: rec.resource?.resource_id || null,
          helpfulness,
        }),
      });
      setFbMsg(helpfulness === 'NOT_NOW' ? 'Got it — we will keep listening.' : 'Thank you — feedback saved.');
      if (helpfulness === 'NOT_NOW') setRec(null);
    } catch (ex) {
      setFbMsg(ex.message);
    }
  }

  return (
    <div className="chat-grid">
      <div className="card stack">
        <div className="between">
          <div>
            <h2>Natural AI Companion</h2>
            <p className="tiny muted">Talk freely — ask questions, vent, or explore gentle support at your own pace.</p>
          </div>
          <div className="row">
            <select className="select" style={{ width: 'auto' }} value={provider} onChange={(e) => setProvider(e.target.value)} aria-label="AI provider">
              <option value="auto">Auto provider</option>
              <option value="rules">Built-in rules (offline)</option>
              <option value="openai">OpenAI (if configured &amp; consented)</option>
              <option value="gemini">Gemini (if configured &amp; consented)</option>
              <option value="local">Local LLM (Ollama)</option>
            </select>
            <button type="button" className="btn btn-secondary btn-sm" onClick={newConv} disabled={streaming} title={streaming ? 'Wait for the current reply to finish' : undefined}>New chat</button>
          </div>
        </div>

        <div className="chat-messages" role="log" aria-live="polite">
          {messages.length === 0 && (
            <div className="banner">Hello — share as much or as little as you like. You can also say &ldquo;just listen&rdquo; anytime.</div>
          )}
          {messages.map((m) => (
            <div key={m.message_id} className={`msg ${m.sender === 'user' ? 'msg-user' : 'msg-assistant'}`}>
              <div>{m.content || (streaming && m.sender === 'assistant' ? 'Thinking…' : '')}</div>
              {m.sender === 'assistant' && m.provider && (
                <div className="msg-meta">source: {m.provider}{m.model ? ` (${m.model})` : ''}</div>
              )}
            </div>
          ))}
          <div ref={endRef} />
        </div>

        {rec?.mode === 'offer_exercise' && rec.intervention && (
          <div className="rec-card">
            <div className="between">
              <strong>Optional suggestion: {rec.intervention.title} ({rec.intervention.duration_mins} min)</strong>
              <span className="pill pill-sage">{rec.intervention.category}</span>
            </div>
            <p className="small muted">{rec.reason}</p>
            <div className="row">
              <button type="button" className="btn btn-primary btn-sm" onClick={() => onOpenExercise(rec.intervention)}>Try this exercise</button>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => sendFeedback('NOT_NOW')}>Not now, keep talking</button>
              <button type="button" className="btn btn-ghost btn-sm" onClick={() => sendFeedback('VERY_HELPFUL')}>Helpful</button>
            </div>
            {fbMsg && <span className="tiny muted">{fbMsg}</span>}
          </div>
        )}

        {err && <div className="banner banner-danger">{err}</div>}
        <form className="row" onSubmit={send}>
          <input
            className="input"
            style={{ flex: 1 }}
            placeholder="Write freely about how you're doing…"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            disabled={streaming}
          />
          <button type="submit" className="btn btn-primary" disabled={streaming || !input.trim()}>
            {streaming ? 'Sending…' : 'Send'}
          </button>
        </form>
      </div>

      <aside className="stack">
        <div className="card stack">
          <h3>Conversations</h3>
          {convs.length === 0 ? <p className="small muted">No saved chats yet.</p> : (
            convs.slice(0, 6).map((c) => (
              <button
                key={c.conversation_id}
                type="button"
                className={`nav-item ${c.conversation_id === activeId ? 'active' : ''}`}
                onClick={() => openConv(c.conversation_id)}
                disabled={streaming}
                title={streaming ? 'Wait for the current reply to finish' : undefined}
              >
                {c.title}
              </button>
            ))
          )}
        </div>

        <div className="card stack">
          <h3>Session Summary (Level 2)</h3>
          <p className="small muted">{summary?.summary_text || 'Builds automatically as you chat.'}</p>
          {summary?.recurring_emotions?.length > 0 && (
            <div className="row">{summary.recurring_emotions.map((e) => <span key={e} className="pill pill-sage">{e.replaceAll('_', ' ')}</span>)}</div>
          )}
          {summary?.reported_symptoms?.length > 0 && (
            <div className="row">{summary.reported_symptoms.map((s) => <span key={s} className="pill pill-teal">{s.replaceAll('_', ' ')}</span>)}</div>
          )}
        </div>

        <div className="card stack">
          <h3>What the app noticed (tentative)</h3>
          {!latestAnalysis ? (
            <p className="small muted">Updates after your message. Never shown as a diagnosis.</p>
          ) : (
            <div className="stack small">
              <div><strong>Emotions:</strong> {latestAnalysis.emotions?.map((e) => `${e.emotion} (${e.provenance})`).join(', ') || 'None clear yet'}</div>
              <div><strong>Needs:</strong> {(latestAnalysis.support_needs || []).map((n) => n.replaceAll('_', ' ')).join(', ') || '–'}</div>
              <p className="tiny muted">Distress source: {latestAnalysis.distress_source}. AI observations are uncertain guesses, not diagnoses.</p>
            </div>
          )}
        </div>
      </aside>
    </div>
  );
}
