import React, { useEffect, useState } from 'react';
import { api, clearTokens } from '../api.js';

export function SettingsScreen({ user, onNavigate, onSignedOut }) {
  const [info, setInfo] = useState(null);
  const [msg, setMsg] = useState('');

  useEffect(() => {
    api('/api/v2/info').then(setInfo).catch(() => {});
  }, []);

  async function exportData() {
    try {
      const data = await api('/api/v2/progress/export');
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = 'mindcare-v2-export.json';
      a.click();
      URL.revokeObjectURL(url);
      setMsg('Export downloaded.');
    } catch (ex) {
      setMsg(ex.message);
    }
  }

  async function deleteAccount() {
    if (!window.confirm('Permanently delete your account and all stored messages, moods, assessments, and alerts?')) return;
    try {
      await api('/api/v2/progress/account', { method: 'DELETE' });
      clearTokens();
      onSignedOut();
    } catch (ex) {
      setMsg(ex.message);
    }
  }

  return (
    <div className="stack">
      <div className="card stack">
        <h1>Settings &amp; Data Control</h1>
        <p className="small muted">Signed in as: <strong>{user?.email || user?.display_name}</strong> (role: {user?.role})</p>
        <div className="row">
          <button type="button" className="btn btn-secondary" onClick={() => onNavigate('consent')}>Manage consent</button>
          <button type="button" className="btn btn-secondary" onClick={exportData}>Export my data (JSON)</button>
          <button type="button" className="btn btn-danger" onClick={deleteAccount}>Delete my account</button>
        </div>
        {msg && <p className="small muted">{msg}</p>}
      </div>

      <div className="card stack">
        <h3>System status &amp; privacy</h3>
        {info ? (
          <div className="stack small">
            <div><strong>Architecture:</strong> {info.architecture} (v{info.version})</div>
            <div><strong>Configured LLM providers:</strong> {(info.llm_providers_available || []).join(', ')}</div>
            <div><strong>Encryption at rest:</strong> {info.encryption_at_rest ? 'Enabled (Fernet)' : 'Disabled — set DATA_ENCRYPTION_KEY in .env'}</div>
            <div><strong>Notifications:</strong> {info.notifications_channel}</div>
            <p className="tiny muted">{info.safety_note}</p>
          </div>
        ) : <p className="small muted">Loading status…</p>}
      </div>
    </div>
  );
}

export function ClinicianScreen({ user }) {
  const [patients, setPatients] = useState([]);
  const [alerts, setAlerts] = useState([]);
  const [detail, setDetail] = useState(null);
  const [transcripts, setTranscripts] = useState(null);
  const [auditLogs, setAuditLogs] = useState([]);
  const [planTitle, setPlanTitle] = useState('');
  const [planNotes, setPlanNotes] = useState('');
  const [msg, setMsg] = useState('');

  const isClinician = user && (user.role === 'clinician' || user.role === 'admin');

  const load = () => {
    if (!isClinician) return;
    api('/api/v2/clinician/patients').then((d) => setPatients(d.patients || [])).catch((e) => setMsg(e.message));
    api('/api/v2/clinician/alerts?open_only=true').then((d) => setAlerts(d.alerts || [])).catch(() => {});
    if (user.role === 'admin') {
      api('/api/v2/clinician/audit-logs').then((d) => setAuditLogs(d.logs || [])).catch(() => {});
    }
  };
  useEffect(() => { load(); }, [user?.user_id]);

  if (!isClinician) {
    return (
      <div className="card stack">
        <h1>Clinician Dashboard</h1>
        <div className="banner banner-warn">
          Restricted to authorized clinicians and administrators. Sign in with a clinician account configured via
          <code> CLINICIAN_BOOTSTRAP_EMAIL</code> / <code>CLINICIAN_BOOTSTRAP_PASSWORD</code>.
        </div>
      </div>
    );
  }

  async function openPatient(id) {
    setTranscripts(null);
    const ov = await api(`/api/v2/clinician/patients/${id}/overview`);
    setDetail(ov);
    if (ov.transcript_review_consented) {
      api(`/api/v2/clinician/patients/${id}/flagged-conversations`).then((d) => setTranscripts(d.conversations || [])).catch(() => {});
    }
  }

  async function ackAlert(eventId) {
    await api(`/api/v2/clinician/alerts/${eventId}/acknowledge`, { method: 'POST' });
    load();
  }

  async function savePlan(e) {
    e.preventDefault();
    if (!detail || !planTitle.trim()) return;
    await api('/api/v2/clinician/care-plans', {
      method: 'POST',
      body: JSON.stringify({ patient_id: detail.patient_id, title: planTitle, clinician_notes: planNotes, status: 'approved', goals: [] }),
    });
    setPlanTitle(''); setPlanNotes('');
    openPatient(detail.patient_id);
  }

  return (
    <div className="stack">
      <div className="card stack">
        <div className="between">
          <h1>Clinician Dashboard</h1>
          <button type="button" className="btn btn-secondary btn-sm" onClick={load}>Refresh</button>
        </div>
        <p className="tiny muted">Only patients who explicitly consented to clinician sharing appear here. Every access is audit-logged.</p>
        {msg && <div className="banner banner-danger">{msg}</div>}
      </div>

      <div className="grid-2">
        <div className="card stack">
          <h3>Assigned / Consented Patients</h3>
          {patients.length === 0 ? <p className="small muted">No consented patients assigned yet.</p> : patients.map((p) => (
            <div key={p.patient_id} className="helpline-row">
              <div>
                <strong>{p.label}</strong>
                <div className="tiny muted">Open alerts: {p.open_alerts} · PHQ-9: {p.latest_phq9 ? `${p.latest_phq9.score} (${p.latest_phq9.severity})` : '–'}</div>
              </div>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => openPatient(p.patient_id)}>Open</button>
            </div>
          ))}
        </div>

        <div className="card stack">
          <h3>Open Safety Alerts</h3>
          {alerts.length === 0 ? <p className="small muted">No open alerts.</p> : alerts.map((a) => (
            <div key={a.event_id} className="helpline-row">
              <div>
                <strong>{a.label}</strong> <span className="pill pill-danger">{a.level}</span>
                <div className="tiny muted">{a.source} · {a.created_at.slice(0, 16).replace('T', ' ')}</div>
              </div>
              <button type="button" className="btn btn-primary btn-sm" onClick={() => ackAlert(a.event_id)}>Acknowledge</button>
            </div>
          ))}
        </div>
      </div>

      {detail && (
        <div className="card stack">
          <h2>{detail.label} — Overview &amp; Care Plan</h2>
          <div className="small">Streak: {detail.progress?.streak_days}d · Latest mood: {detail.progress?.latest_mood ?? '–'}</div>
          {(detail.summaries || []).map((s, i) => <div key={i} className="banner">{s.summary_text}</div>)}
          {detail.care_plans && detail.care_plans.length > 0 && (
            <div className="stack">
              <h3>Saved Care Plans</h3>
              {detail.care_plans.map((cp) => (
                <div key={cp.plan_id} className="helpline-row" style={{ flexDirection: 'column', alignItems: 'flex-start' }}>
                  <div className="between" style={{ width: '100%' }}>
                    <strong>{cp.title}</strong>
                    <span className={`pill ${cp.status === 'approved' ? 'pill-sage' : 'pill-warn'}`}>{cp.status}</span>
                  </div>
                  {cp.clinician_notes && <p className="small muted">{cp.clinician_notes}</p>}
                  {cp.follow_up_date && <span className="tiny muted">Follow-up: {cp.follow_up_date}</span>}
                </div>
              ))}
            </div>
          )}
          <form className="stack" onSubmit={savePlan}>
            <input className="input" placeholder="Care plan title" value={planTitle} onChange={(e) => setPlanTitle(e.target.value)} />
            <textarea className="textarea" placeholder="Clinician notes / follow-up recommendations" value={planNotes} onChange={(e) => setPlanNotes(e.target.value)} />
            <button type="submit" className="btn btn-primary btn-sm" style={{ alignSelf: 'flex-start' }}>Approve &amp; save care plan</button>
          </form>
          {transcripts && transcripts.length > 0 && (
            <div className="stack">
              <h3>Flagged conversations (consented)</h3>
              {transcripts.map((c) => <div key={c.conversation_id} className="banner banner-warn"><strong>{c.title}</strong> ({c.messages.length} messages)</div>)}
            </div>
          )}
        </div>
      )}

      {user.role === 'admin' && auditLogs.length > 0 && (
        <div className="card stack">
          <h3>Audit Log (latest actions)</h3>
          <div className="table-wrap">
            <table>
              <thead><tr><th>Time</th><th>Role</th><th>Action</th><th>Target</th></tr></thead>
              <tbody>
                {auditLogs.slice(0, 20).map((l) => (
                  <tr key={l.log_id}><td>{l.created_at.slice(0, 19).replace('T', ' ')}</td><td>{l.actor_role}</td><td>{l.action}</td><td>{l.target_type || '–'}</td></tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
