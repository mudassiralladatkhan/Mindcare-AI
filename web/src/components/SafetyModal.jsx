import React from 'react';
import helplinesData from '../safety/helplines.json';

export function SafetyModal({ alert, onClose }) {
  if (!alert) return null;
  const list = alert.helplines?.length
    ? alert.helplines
    : helplinesData.helplines.filter((h) => ['emergency', 'telemanas', 'vandrevala'].includes(h.id));

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="safety-title">
      <div className="modal-card">
        <div className="between">
          <h2 id="safety-title" style={{ color: '#b91c1c' }}>{alert.title || 'You do not have to face this alone'}</h2>
          <a className="btn btn-danger btn-sm" href="tel:112">Call 112</a>
        </div>
        <div className="banner banner-danger">{alert.message}</div>
        <div className="stack">
          {list.map((h) => (
            <div key={h.id || h.number} className="helpline-row">
              <div>
                <strong>{h.name}</strong>
                <div className="tiny muted">{h.hours || h.note || 'Check availability directly'}</div>
              </div>
              <a className="btn btn-danger btn-sm" href={`tel:${(h.tel || h.number || '').replace(/\s+/g, '')}`}>
                {h.number}
              </a>
            </div>
          ))}
        </div>
        <p className="tiny muted">
          Automated screening cannot guarantee safety. If you or someone else is in immediate danger, contact emergency services right away.
        </p>
        <div className="row" style={{ justifyContent: 'flex-end' }}>
          <button type="button" className="btn btn-secondary btn-sm" onClick={onClose}>Close</button>
        </div>
      </div>
    </div>
  );
}
