import React, { useEffect, useState } from 'react';
import { api, clearTokens, getAccessToken } from './api.js';
import { SafetyModal } from './components/SafetyModal.jsx';
import { AuthScreen, ConsentScreen, LandingScreen } from './screens/PublicScreens.jsx';
import { DashboardScreen, MoodTrackingScreen, ProgressScreen } from './screens/DashboardScreens.jsx';
import { ChatScreen } from './screens/ChatScreen.jsx';
import { BreathingScreen, CbtScreen, GroundingScreen, RecommendationsScreen } from './screens/PracticeScreens.jsx';
import { AssessmentsScreen, RecoveryStoriesScreen, ResourcesScreen, SupportScreen } from './screens/LibraryScreens.jsx';
import { ClinicianScreen, SettingsScreen } from './screens/PortalScreens.jsx';

const NAV = [
  { group: 'Overview', items: [
    ['landing', 'Home'],
    ['dashboard', 'Dashboard'],
    ['chat', 'AI Companion'],
  ]},
  { group: 'Support Tools', items: [
    ['recommendations', 'Recommendations'],
    ['breathing', 'Breathing'],
    ['grounding', 'Grounding & Movement'],
    ['cbt', 'CBT Activities'],
  ]},
  { group: 'Learn & Track', items: [
    ['assessments', 'Assessments'],
    ['mood', 'Mood Tracking'],
    ['progress', 'Progress & Profile'],
    ['resources', 'Resource Library'],
    ['stories', 'Recovery Stories'],
  ]},
  { group: 'Care & Privacy', items: [
    ['support', 'Professional Support'],
    ['consent', 'Consent & Privacy'],
    ['settings', 'Settings'],
    ['clinician', 'Clinician Portal'],
  ]},
];

const PUBLIC_SCREENS = new Set(['landing', 'auth', 'support', 'resources', 'stories', 'breathing', 'grounding']);

// Higher number = more urgent. Used so a milder alert arriving right after a more serious one
// (e.g. a CRITICAL crisis alert followed moments later by a CHECK_IN) cannot silently replace it
// on screen before the person has had a chance to see it and use the helplines shown with it.
const ALERT_SEVERITY = { CRITICAL: 3, HIGH: 2, CHECK_IN: 1 };

function severityOf(a) {
  return ALERT_SEVERITY[a?.level] ?? 0;
}

export default function App() {
  const [screen, setScreen] = useState('landing');
  const [user, setUser] = useState(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const [alert, setAlert] = useState(null);
  const [selectedExercise, setSelectedExercise] = useState(null);

  function raiseAlert(next) {
    setAlert((current) => (current && severityOf(current) > severityOf(next) ? current : next));
  }

  useEffect(() => {
    if (!getAccessToken()) return;
    api('/api/v2/auth/me').then((u) => { setUser(u); setScreen('dashboard'); }).catch(() => clearTokens());
  }, []);

  function navigate(target) {
    setMenuOpen(false);
    if (!user && !PUBLIC_SCREENS.has(target)) {
      setScreen('auth');
      return;
    }
    setScreen(target);
  }

  function openExercise(ex) {
    setSelectedExercise(ex);
    if (ex.category === 'BREATHING') navigate('breathing');
    else if (ex.category === 'CBT') navigate('cbt');
    else navigate('grounding');
  }

  function signOut() {
    api('/api/v2/auth/logout', { method: 'POST' }).catch(() => {});
    clearTokens();
    setUser(null);
    setScreen('landing');
  }

  function renderScreen() {
    switch (screen) {
      case 'landing': return <LandingScreen onNavigate={navigate} />;
      case 'auth': return <AuthScreen onSignedIn={(u) => { setUser(u); setScreen('dashboard'); }} />;
      case 'consent': return <ConsentScreen user={user} onUserUpdated={setUser} />;
      case 'dashboard': return <DashboardScreen user={user} onNavigate={navigate} />;
      case 'chat': return <ChatScreen user={user} onAlert={raiseAlert} onOpenExercise={openExercise} />;
      case 'recommendations': return <RecommendationsScreen onOpenExercise={openExercise} />;
      case 'breathing': return <BreathingScreen selected={selectedExercise} />;
      case 'grounding': return <GroundingScreen selected={selectedExercise} />;
      case 'cbt': return <CbtScreen />;
      case 'assessments': return <AssessmentsScreen onAlert={raiseAlert} />;
      case 'mood': return <MoodTrackingScreen onAlert={raiseAlert} />;
      case 'progress': return <ProgressScreen />;
      case 'resources': return <ResourcesScreen />;
      case 'stories': return <RecoveryStoriesScreen />;
      case 'support': return <SupportScreen />;
      case 'settings': return <SettingsScreen user={user} onNavigate={navigate} onSignedOut={() => { setUser(null); setScreen('landing'); }} />;
      case 'clinician': return <ClinicianScreen user={user} />;
      default: return <LandingScreen onNavigate={navigate} />;
    }
  }

  return (
    <div className="app-shell">
      <aside className={`sidebar ${menuOpen ? 'open' : ''}`}>
        <div className="brand-row">
          <div className="brand-mark">M</div>
          <div>
            <div className="brand-name">MindCare AI 2.0</div>
            <div className="brand-sub">Mental-health companion</div>
          </div>
        </div>
        {NAV.map((g) => (
          <div key={g.group} className="nav-group">
            <div className="nav-group-label">{g.group}</div>
            {g.items.map(([id, label]) => (
              <button key={id} type="button" className={`nav-item ${screen === id ? 'active' : ''}`} onClick={() => navigate(id)}>
                {label}
              </button>
            ))}
          </div>
        ))}
        <div className="sidebar-footer">
          {user ? (
            <button type="button" className="btn btn-secondary btn-sm" onClick={signOut}>Sign out</button>
          ) : (
            <button type="button" className="btn btn-primary btn-sm" onClick={() => navigate('auth')}>Sign in</button>
          )}
        </div>
      </aside>

      <div className="main-area">
        <header className="topbar">
          <div className="topbar-left">
            <button type="button" className="btn btn-secondary btn-sm mobile-menu-btn" onClick={() => setMenuOpen((o) => !o)}>Menu</button>
            <span className="pill pill-sage">Experimental reflection tool · Not a medical device</span>
          </div>
          <div className="row">
            <button type="button" className="btn btn-danger btn-sm" onClick={() => raiseAlert({ level: 'CRITICAL', message: 'In danger in India? Call 112. To talk to someone free, day or night, call Tele-MANAS on 14416.' })}>
              Get help now (112)
            </button>
          </div>
        </header>
        <main className="content">{renderScreen()}</main>
      </div>

      <SafetyModal alert={alert} onClose={() => setAlert(null)} />
    </div>
  );
}
