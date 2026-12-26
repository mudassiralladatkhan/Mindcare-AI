import React, { useEffect, useState } from 'react';
import { api } from '../api.js';
import { BreathingOrb } from '../components/BreathingOrb.jsx';

export function RecommendationsScreen({ onOpenExercise }) {
  const [text, setText] = useState('');
  const [result, setResult] = useState(null);
  const [msg, setMsg] = useState('');

  async function ask(e) {
    e.preventDefault();
    if (!text.trim()) return;
    setMsg('');
    try {
      setResult(await api('/api/v2/support/recommend', { method: 'POST', body: JSON.stringify({ context_text: text }) }));
    } catch (ex) {
      setMsg(ex.message);
    }
  }

  return (
    <div className="stack">
      <div className="card stack">
        <h1>Personalized Support Recommendations</h1>
        <p className="muted">Describe what feels hard right now. MindCare recommends at most one optional practice — or simply listens if you prefer.</p>
        <form className="stack" onSubmit={ask}>
          <textarea className="textarea" placeholder="e.g. I'm feeling anxious with tight shoulders before exams… or: I just want to vent, no advice" value={text} onChange={(e) => setText(e.target.value)} />
          <div className="row">
            <button type="submit" className="btn btn-primary">Find supportive option</button>
            {msg && <span className="small muted">{msg}</span>}
          </div>
        </form>
      </div>

      {result && (
        <div className="card stack">
          <div className="between">
            <h3>Recommended approach: {result.mode.replaceAll('_', ' ')}</h3>
            <span className="pill pill-sage">Permission-first</span>
          </div>
          <p>{result.reason}</p>
          {result.intervention && (
            <div className="rec-card">
              <strong>{result.intervention.title} ({result.intervention.duration_mins} min)</strong>
              <p className="small muted">{result.intervention.description}</p>
              <button type="button" className="btn btn-primary btn-sm" style={{ alignSelf: 'flex-start' }} onClick={() => onOpenExercise(result.intervention)}>
                Open exercise
              </button>
            </div>
          )}
          {result.resource && (
            <div className="banner">
              <strong>Related reviewed guide:</strong> {result.resource.title}<br />
              <span className="tiny muted">{result.resource.source_org} · {result.resource.evidence_status}</span>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export function BreathingScreen({ selected }) {
  const [exercises, setExercises] = useState([]);
  const [active, setActive] = useState(selected || null);
  const [saved, setSaved] = useState('');

  useEffect(() => {
    api('/api/v2/support/interventions?category=BREATHING').then((d) => {
      const list = d.interventions || [];
      setExercises(list);
      if (selected && selected.category === 'BREATHING') setActive(selected);
      else if (list.length) setActive((prev) => prev || list[0]);
    }).catch(() => {});
  }, [selected?.intervention_id]);

  async function logComplete() {
    if (!active) return;
    try {
      await api('/api/v2/support/interventions/sessions', {
        method: 'POST',
        body: JSON.stringify({ intervention_id: active.intervention_id, status: 'completed' }),
      });
      setSaved('Logged to your progress.');
    } catch { /* guest/offline safe */ }
  }

  return (
    <div className="stack">
      <div className="card stack">
        <h1>Guided Breathing Exercises</h1>
        <p className="muted small">All exercises are optional. Stop immediately if you feel dizzy, breathless, or uncomfortable.</p>
        <div className="row">
          {exercises.map((ex) => (
            <button key={ex.intervention_id} type="button" className={`chip-btn ${active?.intervention_id === ex.intervention_id ? 'selected' : ''}`} onClick={() => { setActive(ex); setSaved(''); }}>
              {ex.title} ({ex.duration_mins} min)
            </button>
          ))}
        </div>
      </div>
      {active && (
        <div className="card stack">
          <h2>{active.title}</h2>
          <p className="muted">{active.description}</p>
          {active.caution && <div className="banner banner-warn">{active.caution}</div>}
          <BreathingOrb exercise={active} onComplete={logComplete} />
          {saved && <p className="pill pill-sage" style={{ alignSelf: 'center' }}>{saved}</p>}
        </div>
      )}
    </div>
  );
}

export function GroundingScreen({ selected }) {
  const [exercises, setExercises] = useState([]);
  const [active, setActive] = useState(selected && (selected.category === 'GROUNDING' || selected.category === 'MOVEMENT') ? selected : null);
  const [checked, setChecked] = useState({});
  const [msg, setMsg] = useState('');

  useEffect(() => {
    api('/api/v2/support/interventions').then((d) => {
      const list = (d.interventions || []).filter((i) => i.category === 'GROUNDING' || i.category === 'MOVEMENT');
      setExercises(list);
      if (selected && (selected.category === 'GROUNDING' || selected.category === 'MOVEMENT')) setActive(selected);
      else if (list.length) setActive((prev) => prev || list[0]);
    }).catch(() => {});
  }, [selected?.intervention_id]);

  async function finish() {
    if (!active) return;
    try {
      await api('/api/v2/support/interventions/sessions', {
        method: 'POST',
        body: JSON.stringify({ intervention_id: active.intervention_id, status: 'completed' }),
      });
      setMsg('Saved completion to your progress.');
    } catch (ex) {
      setMsg(ex.message);
    }
  }

  return (
    <div className="stack">
      <div className="card stack">
        <h1>Grounding &amp; Gentle Movement</h1>
        <p className="muted small">Shift attention gently to the present moment or release tension with light, comfortable movement.</p>
        <div className="row">
          {exercises.map((ex) => (
            <button key={ex.intervention_id} type="button" className={`chip-btn ${active?.intervention_id === ex.intervention_id ? 'selected' : ''}`} onClick={() => { setActive(ex); setChecked({}); setMsg(''); }}>
              {ex.title}
            </button>
          ))}
        </div>
      </div>
      {active && (
        <div className="card stack">
          <div className="between">
            <h2>{active.title}</h2>
            <span className="pill pill-teal">{active.category} · {active.duration_mins} min</span>
          </div>
          <p className="muted">{active.description}</p>
          {active.caution && <div className="banner banner-warn">{active.caution}</div>}
          <div className="stack">
            {(active.steps || []).map((step, i) => (
              <label key={i} className="toggle-row">
                <span>{i + 1}. {step}</span>
                <input type="checkbox" checked={Boolean(checked[i])} onChange={(e) => setChecked({ ...checked, [i]: e.target.checked })} />
              </label>
            ))}
          </div>
          <div className="row">
            <button type="button" className="btn btn-primary" onClick={finish}>Mark complete</button>
            {msg && <span className="small muted">{msg}</span>}
          </div>
        </div>
      )}
    </div>
  );
}

export function CbtScreen() {
  const [situation, setSituation] = useState('');
  const [thought, setThought] = useState('');
  const [factsFor, setFactsFor] = useState('');
  const [factsAgainst, setFactsAgainst] = useState('');
  const [balanced, setBalanced] = useState('');
  const [msg, setMsg] = useState('');

  async function save(e) {
    e.preventDefault();
    const notes = `Situation: ${situation}\nThought: ${thought}\nFacts for: ${factsFor}\nFacts against: ${factsAgainst}\nBalanced view: ${balanced}`;
    try {
      await api('/api/v2/support/interventions/sessions', {
        method: 'POST',
        body: JSON.stringify({ intervention_id: 'cbt_thought_record', status: 'completed', notes }),
      });
      setMsg('Saved privately to your progress (encrypted when DATA_ENCRYPTION_KEY is set).');
      setSituation(''); setThought(''); setFactsFor(''); setFactsAgainst(''); setBalanced('');
    } catch (ex) {
      setMsg(`Could not save: ${ex.message}`);
    }
  }

  return (
    <div className="card stack">
      <h1>CBT Activity — Balanced Thought Record</h1>
      <p className="muted small">Not forced positivity — simply placing a painful thought next to the full facts.</p>
      <form className="stack" onSubmit={save}>
        <div className="field"><label>1. What happened (one neutral sentence)?</label><input className="input" value={situation} onChange={(e) => setSituation(e.target.value)} required /></div>
        <div className="field"><label>2. What automatic thought hurt the most?</label><input className="input" value={thought} onChange={(e) => setThought(e.target.value)} required /></div>
        <div className="grid-2">
          <div className="field"><label>3. Facts that support the thought</label><textarea className="textarea" value={factsFor} onChange={(e) => setFactsFor(e.target.value)} /></div>
          <div className="field"><label>4. Facts that do not fit or offer context</label><textarea className="textarea" value={factsAgainst} onChange={(e) => setFactsAgainst(e.target.value)} /></div>
        </div>
        <div className="field"><label>5. A fairer, kinder thought you&apos;d offer a friend</label><textarea className="textarea" value={balanced} onChange={(e) => setBalanced(e.target.value)} /></div>
        <div className="row">
          <button type="submit" className="btn btn-primary">Save thought record</button>
          {msg && <span className="small muted">{msg}</span>}
        </div>
      </form>
    </div>
  );
}
