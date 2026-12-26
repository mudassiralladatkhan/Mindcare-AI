import React, { useState } from 'react';
import { api, setTokens } from '../api.js';

export function LandingScreen({ onNavigate }) {
  return (
    <div className="stack">
      <div className="sanctuary-hero">
        <div className="stack" style={{ maxWidth: 620 }}>
          <span className="pill pill-sage" style={{ alignSelf: 'flex-start' }}>MindCare AI 2.0 · Calm Reflection Companion</span>
          <h1>Support between moments that matter</h1>
          <p className="muted">
            Talk naturally whenever anxiety, stress, low mood, sleeplessness, or exhaustion feel heavy.
            Behind the scenes, MindCare tracks only tentative patterns you can see, edit, or delete — and offers
            optional evidence-informed tools with safety always coming first.
          </p>
          <div className="row">
            <button type="button" className="btn btn-primary" onClick={() => onNavigate('auth')}>Create account or sign in</button>
            <button type="button" className="btn btn-secondary" onClick={() => onNavigate('support')}>Helplines (112 / 14416)</button>
          </div>
        </div>
      </div>

      <div className="grid-3">
        <div className="card stack">
          <h3>Natural conversation</h3>
          <p className="small muted">Free-form streaming chat supporting configurable OpenAI, Gemini, local models, or an honest offline rule-based fallback.</p>
        </div>
        <div className="card stack">
          <h3>Transparent understanding</h3>
          <p className="small muted">Distinguishes what you explicitly reported from tentative AI inferences — never diagnoses a mental disorder.</p>
        </div>
        <div className="card stack">
          <h3>Independent safety net</h3>
          <p className="small muted">Deterministic crisis checks run before any AI response and work even offline. Automated tools cannot guarantee safety.</p>
        </div>
      </div>

      <div className="banner banner-warn">
        <strong>Important disclaimer:</strong> MindCare AI 2.0 is an experimental supportive reflection tool, not a medical device,
        therapist, or emergency service. In immediate danger in India, call <strong>112</strong> or Tele-MANAS on <strong>14416</strong>.
      </div>
    </div>
  );
}

export function AuthScreen({ onSignedIn }) {
  const [mode, setMode] = useState('login');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [name, setName] = useState('');
  const [storage, setStorage] = useState(true);
  const [extLlm, setExtLlm] = useState(false);
  const [clinShare, setClinShare] = useState(false);
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);

  async function submit(e) {
    e.preventDefault();
    setErr('');
    setBusy(true);
    try {
      const data =
        mode === 'register'
          ? await api('/api/v2/auth/register', {
              method: 'POST',
              body: JSON.stringify({
                email,
                password,
                display_name: name || 'Member',
                data_storage_consent: storage,
                external_llm_consent: extLlm,
                clinician_share_consent: clinShare,
                longitudinal_memory_consent: storage,
              }),
            })
          : await api('/api/v2/auth/login', {
              method: 'POST',
              body: JSON.stringify({ email, password }),
            });
      setTokens(data.access_token, data.refresh_token);
      onSignedIn(data.user);
    } catch (ex) {
      setErr(ex.message);
    } finally {
      setBusy(false);
    }
  }

  async function startGuest() {
    setErr('');
    setBusy(true);
    try {
      const data = await api('/api/v2/auth/guest', {
        method: 'POST',
        body: JSON.stringify({ display_name: 'Guest', data_storage_consent: true, external_llm_consent: false }),
      });
      setTokens(data.access_token, data.refresh_token);
      onSignedIn(data.user);
    } catch (ex) {
      setErr(ex.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="card stack" style={{ maxWidth: 480, margin: '0 auto', width: '100%' }}>
      <div className="row">
        <button type="button" className={`btn btn-sm ${mode === 'login' ? 'btn-primary' : 'btn-secondary'}`} onClick={() => setMode('login')}>Sign in</button>
        <button type="button" className={`btn btn-sm ${mode === 'register' ? 'btn-primary' : 'btn-secondary'}`} onClick={() => setMode('register')}>Create account</button>
      </div>
      <h2>{mode === 'login' ? 'Welcome back' : 'Create your private space'}</h2>
      <form className="stack" onSubmit={submit}>
        {mode === 'register' && (
          <div className="field">
            <label htmlFor="auth-name">Display name (optional pseudonym)</label>
            <input id="auth-name" className="input" value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Alex" />
          </div>
        )}
        <div className="field">
          <label htmlFor="auth-email">Email</label>
          <input id="auth-email" className="input" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
        </div>
        <div className="field">
          <label htmlFor="auth-pw">Password</label>
          <input id="auth-pw" className="input" type="password" required minLength={mode === 'register' ? 8 : 1} value={password} onChange={(e) => setPassword(e.target.value)} />
        </div>
        {mode === 'register' && (
          <div className="stack">
            <label className="toggle-row">
              <span><strong>Save my chats, moods &amp; check-ins</strong><br /><span className="tiny muted">Required for history, summaries, and trends. You can delete anytime.</span></span>
              <input type="checkbox" checked={storage} onChange={(e) => setStorage(e.target.checked)} />
            </label>
            <label className="toggle-row">
              <span><strong>Allow external AI providers (OpenAI / Gemini)</strong><br /><span className="tiny muted">Off by default. When enabled and configured on the server, messages leave this computer.</span></span>
              <input type="checkbox" checked={extLlm} onChange={(e) => setExtLlm(e.target.checked)} />
            </label>
            <label className="toggle-row">
              <span><strong>Share summaries with an assigned clinician</strong><br /><span className="tiny muted">Off by default.</span></span>
              <input type="checkbox" checked={clinShare} onChange={(e) => setClinShare(e.target.checked)} />
            </label>
          </div>
        )}
        {err && <div className="banner banner-danger">{err}</div>}
        <button type="submit" className="btn btn-primary" disabled={busy}>
          {busy ? 'Please wait…' : mode === 'login' ? 'Sign in' : 'Create account'}
        </button>
      </form>
      <div className="between" style={{ borderTop: '1px solid var(--border)', paddingTop: '0.8rem' }}>
        <span className="small muted">Prefer not to share an email?</span>
        <button type="button" className="btn btn-secondary btn-sm" disabled={busy} onClick={startGuest}>Continue as guest</button>
      </div>
    </div>
  );
}

export function ConsentScreen({ user, onUserUpdated }) {
  const initial = user?.consent || {};
  const [form, setForm] = useState({
    data_storage_consent: Boolean(initial.data_storage_consent),
    external_llm_consent: Boolean(initial.external_llm_consent),
    clinician_share_consent: Boolean(initial.clinician_share_consent),
    transcript_review_consent: Boolean(initial.transcript_review_consent),
    longitudinal_memory_consent: Boolean(initial.longitudinal_memory_consent),
  });
  const [status, setStatus] = useState('');

  async function save() {
    setStatus('Saving…');
    try {
      const updated = await api('/api/v2/auth/consent', { method: 'PUT', body: JSON.stringify(form) });
      onUserUpdated(updated);
      setStatus('Privacy preferences saved.');
    } catch (ex) {
      setStatus(`Error: ${ex.message}`);
    }
  }

  const items = [
    ['data_storage_consent', 'Data storage', 'Allow MindCare to store conversations, mood logs, assessments, and exercise notes.'],
    ['longitudinal_memory_consent', 'Cross-session memory', 'Allow structured summaries and patterns across sessions.'],
    ['external_llm_consent', 'External LLM processing', 'Allow sending minimized context to configured OpenAI or Gemini APIs.'],
    ['clinician_share_consent', 'Clinician sharing', 'Allow an assigned clinician to view your trends, assessments, and alerts.'],
    ['transcript_review_consent', 'Flagged transcript review', 'Allow an assigned clinician to read crisis-flagged conversations if needed.'],
  ];

  return (
    <div className="card stack">
      <h1>Consent &amp; Privacy Controls</h1>
      <p className="muted">You stay in control of what is stored and who can see it. Changing consent takes effect immediately.</p>
      <div className="stack">
        {items.map(([key, title, desc]) => (
          <label key={key} className="toggle-row">
            <span><strong>{title}</strong><br /><span className="small muted">{desc}</span></span>
            <input type="checkbox" checked={form[key]} onChange={(e) => setForm({ ...form, [key]: e.target.checked })} />
          </label>
        ))}
      </div>
      <div className="row">
        <button type="button" className="btn btn-primary" onClick={save}>Save preferences</button>
        {status && <span className="small muted">{status}</span>}
      </div>
    </div>
  );
}
