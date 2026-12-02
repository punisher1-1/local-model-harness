import React, {useEffect, useState} from 'react';
import {identity as getIdentity, currentSession} from '../client';
import SkillsPanel from './SkillsPanel';
import MemoryPanel from './MemoryPanel';
import AccountsPanel from './AccountsPanel';
import KbPanel from './KbPanel';
import TestModelPanel from './TestModelPanel';
import '../styles/SettingsModal.css';
import '../styles/ProjectModal.css';

// What the harness grants this credential (read-only; policy is server-owned), plus the
// user's own skills, which shape answers but never change permissions or tools.
function SettingsModal({catalog, hidden = [], onHiddenChanged, userSkills, shareGroups, onSkillsChanged, onDisconnect, onClose}) {
  const [tab, setTab] = useState('connection');
  const [who, setWho] = useState(null);
  const [session, setSession] = useState(null);
  const [error, setError] = useState('');
  const [profileError, setProfileError] = useState('');
  const [saving, setSaving] = useState(false);
  // Memory shows only when this identity may read at least one scope.
  // The knowledge base tab shows when this identity may search the team knowledge base.
  const kb = who?.tools?.includes('kb_search') && who.collections?.includes('team_kb');
  const memory = who?.memory_scopes?.length > 0 && who.memory_permissions?.includes('memory.read');

  async function toggleHidden(id) {
    setSaving(true);
    try { await onHiddenChanged(hidden.includes(id) ? hidden.filter(h => h !== id) : [...hidden, id]); setProfileError(''); }
    catch (e) { setProfileError(e.message); } finally { setSaving(false); }
  }
  const shown = catalog.filter(p => !hidden.includes(p.id)).length;

  useEffect(() => {
    let live = true;
    Promise.all([getIdentity(), currentSession()]).then(([id, s]) => { if (live) { setWho(id); setSession(s); } }, e => live && setError(e.message));
    return () => { live = false; };
  }, []);

  useEffect(() => {
    // Escape while typing (for example in the skill editor) must not discard the draft.
    const onKey = e => e.key === 'Escape' && !e.target.closest?.('input, textarea, select') && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="modal-content" role="dialog" aria-modal="true" aria-labelledby="settings-title" onClick={e => e.stopPropagation()}>
        <div className="modal-header">
          <h2 id="settings-title">Settings</h2>
          <button className="close-btn" aria-label="Close settings" onClick={onClose}>
            <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <line x1="18" y1="6" x2="6" y2="18"></line>
              <line x1="6" y1="6" x2="18" y2="18"></line>
            </svg>
          </button>
        </div>

        <div className="modal-body">
          <div className="settings-sidebar" role="tablist">
            <button role="tab" aria-selected={tab === 'connection'} className={`tab-btn ${tab === 'connection' ? 'active' : ''}`} onClick={() => setTab('connection')}>Connection</button>
            <button role="tab" aria-selected={tab === 'profiles'} className={`tab-btn ${tab === 'profiles' ? 'active' : ''}`} onClick={() => setTab('profiles')}>Profiles</button>
            <button role="tab" aria-selected={tab === 'skills'} className={`tab-btn ${tab === 'skills' ? 'active' : ''}`} onClick={() => setTab('skills')}>Skills</button>
            {kb && <button role="tab" aria-selected={tab === 'kb'} className={`tab-btn ${tab === 'kb' ? 'active' : ''}`} onClick={() => setTab('kb')}>Knowledge base</button>}
            {memory && <button role="tab" aria-selected={tab === 'memory'} className={`tab-btn ${tab === 'memory' ? 'active' : ''}`} onClick={() => setTab('memory')}>Memory</button>}
            {who?.accounts_admin && <button role="tab" aria-selected={tab === 'accounts'} className={`tab-btn ${tab === 'accounts' ? 'active' : ''}`} onClick={() => setTab('accounts')}>Accounts</button>}
            {who?.accounts_admin && <button role="tab" aria-selected={tab === 'test-model'} className={`tab-btn ${tab === 'test-model' ? 'active' : ''}`} onClick={() => setTab('test-model')}>Test model</button>}
          </div>

          <div className="settings-content">
            {tab === 'connection' && (
              <section className="settings-section">
                <h3>Harness identity</h3>
                <p className="setting-desc">{session?.user ? 'Signed in with your identity provider.' : 'Signed in with an access key.'} The browser holds only a session cookie; no key or token is stored in the page. Activity keeps the session alive until the maximum lifetime.</p>
                {error && <p className="error" role="alert">{error}</p>}
                {!who && !error && <p className="muted">Loading…</p>}
                {who && (
                  <dl className="settings-list">
                    {session?.user ? <><dt>Signed in as</dt><dd>{session.user.name || session.user.email}{session.user.name && session.user.email ? ` · ${session.user.email}` : ''}</dd>
                      <dt>Groups</dt><dd>{session.user.groups?.length ? session.user.groups.join(', ') : 'None'}</dd></>
                      : <><dt>Identity</dt><dd>{who.kind} · {who.actor_id}</dd></>}
                    {session && <><dt>Idle timeout</dt><dd>{formatDuration(session.idle_timeout_seconds)} without activity</dd>
                    <dt>Session ends</dt><dd>{new Date(session.expires_at * 1000).toLocaleString()} at the latest</dd></>}
                    {who.expires_at && <><dt>Token expires</dt><dd>{new Date(who.expires_at * 1000).toLocaleString()}</dd></>}
                    <dt>Memory scopes</dt><dd>{who.memory_scopes?.length ? who.memory_scopes.join(', ') : 'None'}</dd>
                  </dl>
                )}
                <button className="btn secondary-btn" onClick={onDisconnect}>Sign out</button>
              </section>
            )}

            {tab === 'memory' && memory && <MemoryPanel scopes={who.memory_scopes} permissions={who.memory_permissions}/>}

            {tab === 'accounts' && who?.accounts_admin && <AccountsPanel/>}

            {tab === 'test-model' && who?.accounts_admin && <TestModelPanel/>}

            {tab === 'kb' && kb && <KbPanel/>}

            {tab === 'skills' && <SkillsPanel skills={userSkills} shareGroups={shareGroups} profiles={catalog.map(p => p.id)} onChanged={onSkillsChanged}/>}

            {tab === 'profiles' && (
              <section className="settings-section">
                <h3>Available profiles</h3>
                <p className="setting-desc">Hide a profile to remove it from your Profile menus. Only your account is affected: other people still see it,
                  and your existing chats on it still open. Prompts, sampling, memory and tools are configured on the harness in profiles.yaml.</p>
                {profileError && <p className="error" role="alert">{profileError}</p>}
                <ul className="profile-list">
                  {catalog.map(p => {
                    const off = hidden.includes(p.id);
                    return (
                      <li key={p.id} className={`profile-row ${off ? 'hidden-profile' : ''}`}>
                        <div className="profile-info">
                          <span className="profile-id">{p.id}{off && <span className="profile-tag">Hidden</span>}</span>
                          <span className="muted">
                            {p.skills.length ? `Workflows: ${p.skills.join(', ')}` : 'No workflows'}
                            {p.server_tools?.length ? ` · Harness tools: ${p.server_tools.join(', ')}` : ''}
                          </span>
                        </div>
                        <button type="button" className="btn secondary-btn" disabled={saving || (!off && shown <= 1)}
                          title={!off && shown <= 1 ? 'At least one profile stays visible' : undefined}
                          aria-label={`${off ? 'Show' : 'Hide'} ${p.id}`} onClick={() => toggleHidden(p.id)}>{off ? 'Show' : 'Hide'}</button>
                      </li>
                    );
                  })}
                </ul>
              </section>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

function formatDuration(seconds) {
  const hours = seconds / 3600;
  return hours >= 1 ? `${+hours.toFixed(1)} hour${hours === 1 ? '' : 's'}` : `${Math.round(seconds / 60)} minutes`;
}

export default SettingsModal;
