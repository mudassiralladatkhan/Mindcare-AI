import React, { useEffect, useState } from 'react';

export function BreathingOrb({ exercise, onComplete }) {
  const phases = exercise?.breathing?.phases || [
    { label: 'Breathe in gently', seconds: 4, action: 'inhale' },
    { label: 'Breathe out slowly', seconds: 6, action: 'exhale' },
  ];
  const totalCycles = Math.min(exercise?.breathing?.cycles || 6, 8);
  const [running, setRunning] = useState(false);
  const [phaseIdx, setPhaseIdx] = useState(0);
  const [cycle, setCycle] = useState(1);
  const [secondsLeft, setSecondsLeft] = useState(phases[0].seconds);
  const [done, setDone] = useState(false);

  useEffect(() => {
    setRunning(false);
    setPhaseIdx(0);
    setCycle(1);
    setSecondsLeft(phases[0].seconds);
    setDone(false);
  }, [exercise?.intervention_id]);

  useEffect(() => {
    if (!running) return undefined;
    const id = setTimeout(() => {
      if (secondsLeft > 1) {
        setSecondsLeft((s) => s - 1);
      } else if (phaseIdx < phases.length - 1) {
        const next = phaseIdx + 1;
        setPhaseIdx(next);
        setSecondsLeft(phases[next].seconds);
      } else if (cycle < totalCycles) {
        setCycle((c) => c + 1);
        setPhaseIdx(0);
        setSecondsLeft(phases[0].seconds);
      } else {
        setRunning(false);
        setDone(true);
        onComplete?.();
      }
    }, 1000);
    return () => clearTimeout(id);
  }, [running, secondsLeft, phaseIdx, cycle, totalCycles, phases, onComplete]);

  const current = phases[phaseIdx];
  return (
    <div className="stack" style={{ alignItems: 'center', textAlign: 'center' }}>
      <div className="orb-wrap">
        <div
          className={`orb ${running ? current.action : ''}`}
          style={{ '--orb-secs': `${current.seconds}s` }}
          aria-live="polite"
        >
          <div>
            <div>{done ? 'Complete' : running ? current.label : 'Ready'}</div>
            {running && <div style={{ fontSize: '2rem', marginTop: '0.2rem' }}>{secondsLeft}</div>}
          </div>
        </div>
      </div>
      <p className="muted small">
        {done ? 'Well done for taking a gentle pause.' : `Cycle ${cycle} of ${totalCycles} · Stop anytime if dizzy or uncomfortable.`}
      </p>
      <div className="row">
        {!running ? (
          <button type="button" className="btn btn-primary" onClick={() => { setDone(false); setCycle(1); setPhaseIdx(0); setSecondsLeft(phases[0].seconds); setRunning(true); }}>
            {done ? 'Start again' : 'Start breathing'}
          </button>
        ) : (
          <button type="button" className="btn btn-secondary" onClick={() => setRunning(false)}>
            Stop
          </button>
        )}
      </div>
    </div>
  );
}
