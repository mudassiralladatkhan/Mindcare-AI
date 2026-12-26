import React, { useEffect, useState } from 'react';
import { api } from '../api.js';
import { SimpleLineChart } from '../components/SimpleChart.jsx';

// The browser's own local calendar date (YYYY-MM-DD), not UTC — used so streaks and "today" are
// based on the person's own day, not the server's, which can disagree for anyone outside the
// server's timezone.
function localDateIso(d = new Date()) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

function buildWeekStrip(loggedDates) {
  const today = new Date();
  const start = new Date(today);
  start.setDate(today.getDate() - today.getDay());
  return Array.from({ length: 7 }, (_, i) => {
    const d = new Date(start);
    d.setDate(start.getDate() + i);
    const iso = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
    return {
      iso,
      letter: ['S', 'M', 'T', 'W', 'T', 'F', 'S'][i],
      num: d.getDate(),
      isToday: d.toDateString() === today.toDateString(),
      hasLog: loggedDates.has(iso),
    };
  });
}

export function DashboardScreen({ user, onNavigate }) {
  const [progress, setProgress] = useState(null);
  useEffect(() => {
    if (!user) return;
    api(`/api/v2/progress/overview?local_date=${localDateIso()}`).then(setProgress).catch(() => {});
  }, [user]);

  const loggedDates = new Set((progress?.daily_series || []).map((d) => d.date));
  const week = buildWeekStrip(loggedDates);
  const monthLabel = new Date().toLocaleDateString('en-GB', { month: 'long', year: 'numeric' });

  return (
    <div className="stack">
      <div className="sanctuary-hero">
        <div className="stack" style={{ maxWidth: 560 }}>
          <span className="pill pill-sage" style={{ alignSelf: 'flex-start' }}>Daily Wellness Sanctuary</span>
          <h1>Welcome back{user?.display_name ? `, ${user.display_name}` : ''}</h1>
          <p className="muted">
            Take a quiet moment to check in with your mind and body. Start a natural conversation, track your rhythm,
            or explore a gentle regulation practice.
          </p>
        </div>
        <div className="row">
          <button type="button" className="btn btn-primary" onClick={() => onNavigate('chat')}>Talk to Companion</button>
          <button type="button" className="btn btn-secondary" onClick={() => onNavigate('mood')}>Log today&apos;s mood</button>
        </div>
      </div>

      <div className="card stack">
        <div className="between">
          <h3>{monthLabel}</h3>
          <span className="small muted">Dots show days with your own mood entries</span>
        </div>
        <div className="calendar-strip">
          {week.map((day) => (
            <div key={day.iso} className={`cal-day ${day.isToday ? 'today' : ''}`}>
              <span>{day.letter}</span>
              <strong>{day.num}</strong>
              {day.hasLog && <span className="cal-dot" />}
            </div>
          ))}
        </div>
      </div>

      <div className="grid-4">
        <div className="card stack"><span className="tiny muted">LATEST MOOD</span><div className="kpi-num">{progress?.latest_mood ? `${progress.latest_mood}/10` : '–'}</div></div>
        <div className="card stack"><span className="tiny muted">AVG SLEEP (30D)</span><div className="kpi-num">{progress?.average_sleep_30d != null ? `${progress.average_sleep_30d}h` : '–'}</div></div>
        <div className="card stack"><span className="tiny muted">CHECK-IN STREAK</span><div className="kpi-num">{progress?.streak_days ? `${progress.streak_days}d` : '–'}</div></div>
        <div className="card stack"><span className="tiny muted">PRACTICES DONE</span><div className="kpi-num">{progress?.completed_interventions ?? '–'}</div></div>
      </div>

      <div className="grid-2">
        <SimpleLineChart
          title="Average Mood"
          points={(progress?.daily_series || []).map((d) => ({ label: d.date, value: d.mood_score }))}
          min={1}
          max={10}
          color="#3b9b72"
          unit="/10"
        />

        <div className="card stack">
          <div>
            <h3>Daily Tasks</h3>
            <p className="small muted">Optional practices — choose what fits today</p>
          </div>
          <div className="tasks-2x2">
            <button type="button" className="task-tile" onClick={() => onNavigate('assessments')}>
              <span className="task-icon task-purple">📋</span>
              <span><strong>Wellbeing Check</strong><br /><span className="tiny muted">PHQ-9 · GAD-7 · PSS-10</span></span>
            </button>
            <button type="button" className="task-tile" onClick={() => onNavigate('grounding')}>
              <span className="task-icon task-teal">🌿</span>
              <span><strong>Grounding</strong><br /><span className="tiny muted">5-4-3-2-1 Senses</span></span>
            </button>
            <button type="button" className="task-tile" onClick={() => onNavigate('cbt')}>
              <span className="task-icon task-orange">✍️</span>
              <span><strong>CBT Reflection</strong><br /><span className="tiny muted">Balanced Thought Record</span></span>
            </button>
            <button type="button" className="task-tile" onClick={() => onNavigate('breathing')}>
              <span className="task-icon task-pink">🫁</span>
              <span><strong>Deep Breathing</strong><br /><span className="tiny muted">Animated Breathing Orb</span></span>
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

const ACTIVITIES = ['Exercise', 'Time outdoors', 'Breathing', 'Time with others', 'Study / work pressure', 'Late screen time', 'Caffeine'];

export function MoodTrackingScreen({ onAlert }) {
  const now = new Date();
  const today = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;
  const [mood, setMood] = useState('');
  const [distress, setDistress] = useState('');
  const [energy, setEnergy] = useState('');
  const [sleepHours, setSleepHours] = useState('');
  const [stress, setStress] = useState('');
  const [functioning, setFunctioning] = useState('');
  const [activities, setActivities] = useState([]);
  const [note, setNote] = useState('');
  const [entries, setEntries] = useState([]);
  const [msg, setMsg] = useState('');

  const load = () => api('/api/v2/progress/moods').then((d) => setEntries(d.entries || [])).catch(() => {});
  useEffect(() => { load(); }, []);

  function toggleActivity(a) {
    setActivities((prev) => (prev.includes(a) ? prev.filter((x) => x !== a) : [...prev, a]));
  }

  async function submit(e) {
    e.preventDefault();
    if (!mood) { setMsg('Please choose your mood score first.'); return; }
    setMsg('Saving…');
    try {
      const res = await api('/api/v2/progress/moods', {
        method: 'POST',
        body: JSON.stringify({
          entry_date: today,
          mood_score: Number(mood),
          distress_score: distress ? Number(distress) : null,
          energy_level: energy || null,
          sleep_hours: sleepHours === '' ? null : Number(sleepHours),
          stress_level: stress ? Number(stress) : null,
          functioning_score: functioning ? Number(functioning) : null,
          activities,
          reflection_note: note.trim() || null,
        }),
      });
      if (res.alert) onAlert(res.alert);
      setMsg('Saved.');
      setMood(''); setDistress(''); setEnergy(''); setSleepHours(''); setStress(''); setFunctioning(''); setActivities([]); setNote('');
      load();
    } catch (ex) {
      setMsg(`Not saved: ${ex.message}`);
    }
  }

  return (
    <div className="stack">
      <div className="card stack">
        <h1>Daily Mood &amp; Wellbeing Tracking</h1>
        <p className="muted small">Record what you actually experienced today. Nothing is preselected.</p>
        <form className="stack" onSubmit={submit}>
          <div className="grid-3">
            <div className="field">
              <label htmlFor="m-mood">Mood (1–10) *</label>
              <input id="m-mood" className="input" type="number" min="1" max="10" value={mood} onChange={(e) => setMood(e.target.value)} />
            </div>
            <div className="field">
              <label htmlFor="m-dist">Distress (1–10)</label>
              <input id="m-dist" className="input" type="number" min="1" max="10" value={distress} onChange={(e) => setDistress(e.target.value)} />
            </div>
            <div className="field">
              <label htmlFor="m-sleep">Sleep hours (0–24)</label>
              <input id="m-sleep" className="input" type="number" min="0" max="24" step="0.5" value={sleepHours} onChange={(e) => setSleepHours(e.target.value)} />
            </div>
            <div className="field">
              <label htmlFor="m-stress">Stress (1–5)</label>
              <input id="m-stress" className="input" type="number" min="1" max="5" value={stress} onChange={(e) => setStress(e.target.value)} />
            </div>
            <div className="field">
              <label htmlFor="m-func">Daily functioning (1–5)</label>
              <input id="m-func" className="input" type="number" min="1" max="5" value={functioning} onChange={(e) => setFunctioning(e.target.value)} />
            </div>
            <div className="field">
              <label htmlFor="m-energy">Energy</label>
              <select id="m-energy" className="select" value={energy} onChange={(e) => setEnergy(e.target.value)}>
                <option value="">Not specified</option>
                <option value="LOW">Low</option>
                <option value="MEDIUM">Medium</option>
                <option value="HIGH">High</option>
              </select>
            </div>
          </div>
          <div className="field">
            <label>Activities &amp; context</label>
            <div className="row">
              {ACTIVITIES.map((a) => (
                <button key={a} type="button" className={`chip-btn ${activities.includes(a) ? 'selected' : ''}`} onClick={() => toggleActivity(a)}>{a}</button>
              ))}
            </div>
          </div>
          <div className="field">
            <label htmlFor="m-note">Reflection note (optional)</label>
            <textarea id="m-note" className="textarea" value={note} onChange={(e) => setNote(e.target.value)} />
          </div>
          <div className="row">
            <button type="submit" className="btn btn-primary">Save check-in</button>
            {msg && <span className="small muted">{msg}</span>}
          </div>
        </form>
      </div>

      <div className="card stack">
        <h3>Recent entries</h3>
        <div className="table-wrap">
          <table>
            <thead><tr><th>Date</th><th>Mood</th><th>Sleep</th><th>Stress</th><th>Activities</th><th>Note</th></tr></thead>
            <tbody>
              {entries.length === 0 ? (
                <tr><td colSpan="6" className="muted">No entries yet.</td></tr>
              ) : entries.map((en) => (
                <tr key={en.entry_id}>
                  <td>{en.entry_date}</td>
                  <td>{en.mood_score}/10</td>
                  <td>{en.sleep_hours ?? '–'}</td>
                  <td>{en.stress_level ?? '–'}</td>
                  <td>{(en.activities || []).join(', ') || '–'}</td>
                  <td>{en.reflection_note || '–'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

export function ProgressScreen() {
  const [progress, setProgress] = useState(null);
  const [profile, setProfile] = useState(null);

  const loadAll = () => {
    api(`/api/v2/progress/overview?local_date=${localDateIso()}`).then(setProgress).catch(() => {});
    api('/api/v2/profile').then(setProfile).catch(() => {});
  };
  useEffect(() => { loadAll(); }, []);

  async function confirmTrigger(id) {
    await api(`/api/v2/profile/triggers/${id}`, { method: 'PATCH', body: JSON.stringify({ user_confirmed: true }) });
    loadAll();
  }
  async function deleteTrigger(id) {
    await api(`/api/v2/profile/triggers/${id}`, { method: 'DELETE' });
    loadAll();
  }
  async function deleteSymptom(id) {
    await api(`/api/v2/profile/symptoms/${id}`, { method: 'DELETE' });
    loadAll();
  }

  return (
    <div className="stack">
      <div className="between">
        <h1>Progress &amp; Mental-State Profile</h1>
        <span className="pill pill-sage">User-reported vs AI-inferred</span>
      </div>
      {progress?.disclaimer && <div className="banner">{progress.disclaimer}</div>}

      <div className="grid-2">
        <SimpleLineChart title="Mood Trend (1–10)" points={(progress?.daily_series || []).map((d) => ({ label: d.date, value: d.mood_score }))} min={1} max={10} color="#3b9b72" />
        <SimpleLineChart title="Sleep Duration (hours)" points={(progress?.daily_series || []).map((d) => ({ label: d.date, value: d.sleep_hours }))} min={0} max={12} color="#0f766e" unit="h" />
        <SimpleLineChart title="PHQ-9 History" points={(progress?.assessment_trends?.['PHQ-9'] || []).map((r) => ({ label: r.taken_at.slice(0, 10), value: r.total_score }))} min={0} max={27} color="#6d28d9" />
        <SimpleLineChart title="GAD-7 History" points={(progress?.assessment_trends?.['GAD-7'] || []).map((r) => ({ label: r.taken_at.slice(0, 10), value: r.total_score }))} min={0} max={21} color="#c2410c" />
      </div>

      {progress?.patterns?.length > 0 && (
        <div className="card stack">
          <h3>Patterns in your entries</h3>
          {progress.patterns.map((p, i) => <div key={i} className="banner">{p}</div>)}
        </div>
      )}

      <div className="card stack">
        <h2>My Level-3 Mental-State Profile</h2>
        <p className="small muted">{profile?.disclaimer}</p>
        <div className="grid-2">
          <div className="stack">
            <h3>Reported symptoms</h3>
            {(profile?.reported_symptoms || []).length === 0 ? <p className="muted small">None logged yet.</p> : (
              profile.reported_symptoms.map((s) => (
                <div key={s.symptom_id} className="helpline-row">
                  <div>
                    <strong>{s.symptom_name.replaceAll('_', ' ')}</strong>{' '}
                    <span className="pill pill-sage">{s.provenance}</span>
                  </div>
                  <button type="button" className="btn btn-ghost btn-sm" onClick={() => deleteSymptom(s.symptom_id)}>Remove</button>
                </div>
              ))
            )}
          </div>
          <div className="stack">
            <h3>Triggers (confirm or remove)</h3>
            {(profile?.triggers || []).length === 0 ? <p className="muted small">None noticed yet.</p> : (
              profile.triggers.map((t) => (
                <div key={t.trigger_id} className="helpline-row">
                  <div>
                    <strong>{t.label.replaceAll('_', ' ')}</strong>{' '}
                    <span className={`pill ${t.provenance === 'user_reported' ? 'pill-sage' : 'pill-warn'}`}>{t.provenance}</span>
                  </div>
                  <div className="row">
                    {!t.user_confirmed && <button type="button" className="btn btn-secondary btn-sm" onClick={() => confirmTrigger(t.trigger_id)}>Confirm</button>}
                    <button type="button" className="btn btn-ghost btn-sm" onClick={() => deleteTrigger(t.trigger_id)}>Remove</button>
                  </div>
                </div>
              ))
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
