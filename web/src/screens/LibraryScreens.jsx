import React, { useEffect, useState } from 'react';
import { api } from '../api.js';
import helplinesData from '../safety/helplines.json';

export function AssessmentsScreen({ onAlert }) {
  const [catalog, setCatalog] = useState([]);
  const [selected, setSelected] = useState(null);
  const [answers, setAnswers] = useState({});
  const [result, setResult] = useState(null);
  const [history, setHistory] = useState([]);
  const [err, setErr] = useState('');

  const loadHistory = () => api('/api/v2/assessments/history').then((d) => setHistory(d.results || [])).catch(() => {});
  useEffect(() => {
    api('/api/v2/assessments').then((d) => {
      const list = d.assessments || [];
      setCatalog(list);
      if (list.length) setSelected(list[0]);
    }).catch(() => {});
    loadHistory();
  }, []);

  async function submit(e) {
    e.preventDefault();
    if (!selected) return;
    const arr = selected.questions.map((_, i) => answers[i]);
    if (arr.some((v) => v === undefined)) {
      setErr('Please answer every question before scoring.');
      return;
    }
    setErr('');
    try {
      const res = await api(`/api/v2/assessments/${selected.code}/submit`, {
        method: 'POST',
        body: JSON.stringify({ answers: arr }),
      });
      setResult(res);
      if (res.alert) onAlert(res.alert);
      loadHistory();
    } catch (ex) {
      setErr(ex.message);
    }
  }

  return (
    <div className="stack">
      <div className="card stack">
        <h1>Wellbeing Assessments &amp; Monitoring</h1>
        <p className="muted small">Screening and self-monitoring tools only — NOT a medical diagnosis.</p>
        <div className="row">
          {catalog.map((a) => (
            <button key={a.code} type="button" className={`chip-btn ${selected?.code === a.code ? 'selected' : ''}`} onClick={() => { setSelected(a); setAnswers({}); setResult(null); setErr(''); }}>
              {a.code}
            </button>
          ))}
        </div>
      </div>

      {selected && (
        <div className="card stack">
          <h2>{selected.title}</h2>
          <p className="small muted">{selected.timeframe}</p>
          <div className="banner">{selected.license_note}</div>
          <form className="stack" onSubmit={submit}>
            {selected.questions.map((q, idx) => (
              <div key={idx} className="stack" style={{ padding: '0.75rem', border: '1px solid var(--border)', borderRadius: 12 }}>
                <strong>{idx + 1}. {q}</strong>
                <div className="row">
                  {selected.scale_labels.map((lbl, vIdx) => {
                    const val = selected.scale_values[vIdx];
                    return (
                      <button key={val} type="button" className={`chip-btn ${answers[idx] === val ? 'selected' : ''}`} onClick={() => setAnswers({ ...answers, [idx]: val })}>
                        {val} · {lbl}
                      </button>
                    );
                  })}
                </div>
              </div>
            ))}
            {err && <div className="banner banner-danger">{err}</div>}
            <button type="submit" className="btn btn-primary" style={{ alignSelf: 'flex-start' }}>Score &amp; save</button>
          </form>
          {result && (
            <div className="banner">
              <strong>{result.assessment_code}: {result.total_score} / {result.max_score} — {result.severity_label}</strong>
              <p className="small">{result.interpretation}</p>
            </div>
          )}
        </div>
      )}

      <div className="card stack">
        <h3>Past results</h3>
        {history.length === 0 ? <p className="small muted">No completed assessments yet.</p> : (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Date</th><th>Instrument</th><th>Score</th><th>Band</th></tr></thead>
              <tbody>
                {history.map((r) => (
                  <tr key={r.result_id}>
                    <td>{r.taken_at.slice(0, 10)}</td>
                    <td>{r.assessment_code}</td>
                    <td>{r.total_score}</td>
                    <td>{r.severity_label}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}

export function ResourcesScreen() {
  const [q, setQ] = useState('');
  const [topic, setTopic] = useState('');
  const [items, setItems] = useState([]);

  const load = (query = q, tp = topic) => {
    const params = new URLSearchParams();
    if (query.trim()) params.set('q', query.trim());
    if (tp) params.set('topic', tp);
    api(`/api/v2/support/resources?${params.toString()}`).then((d) => setItems(d.resources || [])).catch(() => {});
  };
  useEffect(() => { load('', ''); }, []);

  return (
    <div className="stack">
      <div className="card stack">
        <h1>Reviewed Educational Resource Library</h1>
        <p className="muted small">Evidence-informed education covering nervous-system basics, CBT, sleep, gentle movement, and professional support. Every entry lists its source, review date, and limitations.</p>
        <form className="row" onSubmit={(e) => { e.preventDefault(); load(q, topic); }}>
          <input className="input" style={{ flex: 1 }} placeholder="Search: nervous system, sleep, rumination, movement…" value={q} onChange={(e) => setQ(e.target.value)} />
          <select className="select" style={{ width: 'auto' }} value={topic} onChange={(e) => { setTopic(e.target.value); load(q, e.target.value); }}>
            <option value="">All topics</option>
            <option value="nervous_system">Nervous system</option>
            <option value="cbt">CBT &amp; thinking</option>
            <option value="sleep">Sleep</option>
            <option value="movement">Gentle movement</option>
            <option value="regulation">Breathing &amp; grounding</option>
            <option value="professional_support">Professional support</option>
          </select>
          <button type="submit" className="btn btn-primary btn-sm">Search</button>
        </form>
      </div>

      <div className="grid-2">
        {items.map((r) => (
          <article key={r.resource_id} className="card stack">
            <div className="between">
              <span className="pill pill-sage">{r.resource_type}</span>
              <span className="tiny muted">Reviewed: {r.review_date}</span>
            </div>
            <h3>{r.title}</h3>
            <p className="small muted">{r.summary}</p>
            <p className="small" style={{ whiteSpace: 'pre-wrap' }}>{r.body_text}</p>
            <div className="tiny muted">
              <strong>Source:</strong> {r.source_org}<br />
              <strong>Status:</strong> {r.evidence_status}<br />
              <strong>Limitations:</strong> {r.limitations}
            </div>
            {r.url && (
              <a className="btn btn-secondary btn-sm" style={{ alignSelf: 'flex-start' }} href={r.url} target="_blank" rel="noreferrer">
                Open source link
              </a>
            )}
          </article>
        ))}
      </div>
    </div>
  );
}

export function RecoveryStoriesScreen() {
  const [data, setData] = useState({ policy: '', stories: [] });
  useEffect(() => {
    api('/api/v2/support/recovery-stories').then(setData).catch(() => {});
  }, []);

  return (
    <div className="stack">
      <div className="card stack">
        <h1>Recovery Stories Library</h1>
        <div className="banner">{data.policy || 'Only authentic, consent-verified, reviewed real stories are shown here. MindCare AI never fabricates testimonials.'}</div>
        {data.stories.length === 0 ? (
          <div className="stack" style={{ padding: '1.5rem 0', textAlign: 'center' }}>
            <h3>No verified stories published yet</h3>
            <p className="muted small">
              Rather than inventing fictional testimonials or claiming guaranteed recovery outcomes, this space stays intentionally empty
              until permission-based, reviewed lived-experience stories are added.
            </p>
          </div>
        ) : (
          <div className="grid-2">
            {data.stories.map((s) => (
              <article key={s.resource_id} className="card stack">
                <h3>{s.title}</h3>
                <p className="small">{s.body_text}</p>
                <p className="tiny muted">{s.source_org} · Reviewed {s.review_date}</p>
              </article>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

export function SupportScreen() {
  return (
    <div className="stack">
      <div className="card stack">
        <h1>Professional Support &amp; Crisis Helplines</h1>
        <div className="banner banner-danger">
          In immediate danger in India? Call <strong><a href="tel:112">112</a></strong> or go to the nearest hospital emergency department.
        </div>
        <div className="grid-2">
          {helplinesData.helplines.map((h) => (
            <div key={h.id} className="helpline-row">
              <div>
                <strong>{h.name}</strong>
                <div className="tiny muted">{h.hours || h.note || ''}</div>
                {h.description && <div className="tiny muted">{h.description}</div>}
              </div>
              <a className="btn btn-danger btn-sm" href={`tel:${(h.tel || h.number).replace(/\s+/g, '')}`}>{h.number}</a>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
