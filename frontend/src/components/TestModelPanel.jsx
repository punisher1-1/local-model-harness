import React, {useEffect, useState} from 'react';
import {testEndpointRequest} from '../client';

const EMPTY = {base_url: '', model: '', api_key: '', context_window: ''};

// Settings > Test model (accounts_admin only): an OpenAI-compatible endpoint, such as Unsloth,
// llama.cpp, LM Studio or a hosted API, for profiles that set `backend: test` in profiles.yaml.
// The saved API key never comes back to the page; leaving the field blank keeps it.
function TestModelPanel() {
  const [saved, setSaved] = useState(null);
  const [form, setForm] = useState(EMPTY);
  const [removeKey, setRemoveKey] = useState(false);
  const [error, setError] = useState('');
  const [status, setStatus] = useState(null);
  const [busy, setBusy] = useState(false);

  function show(data) {
    setSaved(data);
    setForm(data.configured ? {base_url: data.base_url, model: data.model, api_key: '', context_window: data.context_window || ''} : EMPTY);
    setRemoveKey(false);
  }

  useEffect(() => { testEndpointRequest().then(show, e => setError(e.message)); }, []);

  async function run(work) {
    setBusy(true); setError(''); setStatus(null);
    try { await work(); } catch (e) { setError(e.message); } finally { setBusy(false); }
  }

  const save = e => {
    e.preventDefault();
    run(async () => {
      const key = removeKey ? '' : (form.api_key.trim() || null);
      show(await testEndpointRequest('', 'PUT', {base_url: form.base_url, model: form.model,
        api_key: key, context_window: form.context_window ? Number(form.context_window) : null}));
      setStatus({ok: true, message: 'Saved. Use Check connection to confirm the server answers.'});
    });
  };
  const check = () => run(async () => setStatus(await testEndpointRequest('/check', 'POST')));
  const clear = () => {
    if (!window.confirm('Remove the test endpoint? Test profiles stop working until one is saved again.')) return;
    run(async () => { await testEndpointRequest('', 'DELETE'); show({configured: false, profiles: saved?.profiles || []}); });
  };
  const set = field => e => setForm({...form, [field]: e.target.value});

  return (
    <form className="settings-section skill-editor" onSubmit={save}>
      <h3>Test model</h3>
      <p className="setting-desc">
        A second model server for trying a model the main server can't run yet: any OpenAI-compatible API, such as Unsloth,
        llama.cpp, LM Studio or a hosted provider. Only profiles that set <code>backend: test</code> use it. Tool profiles also need
        an exact <code>token_count_mode</code> (<code>unsloth</code> or <code>llamacpp</code>). Everything those chats send goes to
        this server, tool results included.
      </p>
      {saved && <p className="muted">{saved.profiles.length
        ? `Profiles using it: ${saved.profiles.join(', ')}.`
        : 'No profile uses it yet: add one with backend: test to profiles.local.yaml.'}</p>}
      {saved && <p className="muted">Allowed hosts (HARNESS_TEST_ENDPOINT_HOSTS): {saved.allowed_hosts.join(', ')}</p>}
      {error && <p className="error" role="alert">{error}</p>}
      {!saved && !error && <p className="muted">Loading…</p>}
      {saved && <>
        <label className="field">Base URL
          <input value={form.base_url} required maxLength={500} placeholder="http://gpu-node:8001/v1" onChange={set('base_url')}/>
        </label>
        <label className="field">Model ID
          <input value={form.model} required maxLength={256} placeholder="inkling-2-mini" onChange={set('model')}/>
        </label>
        <label className="field">API key
          <input type="password" autoComplete="off" value={form.api_key} maxLength={1000} disabled={removeKey}
            placeholder={saved.has_key ? 'Saved; leave blank to keep it' : 'Optional'} onChange={set('api_key')}/>
        </label>
        {saved.has_key && <label className="skill-share-option">
          <input type="checkbox" checked={removeKey} onChange={e => setRemoveKey(e.target.checked)}/> Remove the saved key
        </label>}
        <label className="field">Context window (tokens)
          <input type="number" min={1024} max={2000000} value={form.context_window} placeholder="Optional; caps the profile's window"
            onChange={set('context_window')}/>
        </label>
        {status && <p className={status.ok ? 'muted' : 'error'} role="status">{status.message}
          {status.models?.length > 0 && !status.ok && <> Served: {status.models.join(', ')}</>}</p>}
        <div className="skill-editor-actions">
          {saved.configured && <button type="button" className="btn danger-btn" disabled={busy} onClick={clear}>Remove</button>}
          <span className="spacer"></span>
          {saved.configured && <button type="button" className="btn secondary-btn" disabled={busy} onClick={check}>Check connection</button>}
          <button type="submit" className="btn primary-btn" disabled={busy || !form.base_url.trim() || !form.model.trim()}>Save</button>
        </div>
        {saved.configured && <p className="muted">Last saved {new Date(saved.updated_at).toLocaleString()}.</p>}
      </>}
    </form>
  );
}

export default TestModelPanel;
