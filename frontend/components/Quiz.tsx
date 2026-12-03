'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import axios from 'axios';
import { Questionnaire, createHttpController, type AttemptCreated, type AttemptRead, type State } from '@questionair/react';
import '@questionair/react/styles.css';
import { API_BASE_URL, get, post } from '@/utils/api';

type Resume = { base_url: string; attempt_id: string; capability: string };
type Loaded = AttemptRead;
type Active = Loaded & { credentials: Resume; controller: ReturnType<typeof createHttpController> };

const prefix = 'questionair:attempt:';
const keyFor = (state: State) => `${prefix}${encodeURIComponent(state.form_id)}:${encodeURIComponent(state.revision)}`;

function parseResume(value: unknown): Resume {
  if (!value || typeof value !== 'object') throw new Error('Invalid resume file.');
  const data = value as Record<string, unknown>;
  if (typeof data.base_url !== 'string' || typeof data.attempt_id !== 'string' || !data.attempt_id || typeof data.capability !== 'string' || !data.capability || data.base_url !== API_BASE_URL) {
    throw new Error('This resume file is invalid or belongs to a different server.');
  }
  return { base_url: data.base_url, attempt_id: data.attempt_id, capability: data.capability };
}

export function Quiz({ subject, formId, onFinish }: { subject?: string; formId?: string; onFinish?: () => void }) {
  const [active, setActive] = useState<Active | null>(null);
  const [saved, setSaved] = useState<{ key: string; label: string; credentials: Resume }[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [count, setCount] = useState('1');
  const request = useRef<AbortController | null>(null);
  const controller = useRef<ReturnType<typeof createHttpController> | null>(null);

  const listSaved = useCallback(() => {
    const entries: { key: string; label: string; credentials: Resume }[] = [];
    for (let i = 0; i < sessionStorage.length; i++) {
      const key = sessionStorage.key(i);
      if (!key?.startsWith(prefix)) continue;
      try {
        const credentials = parseResume(JSON.parse(sessionStorage.getItem(key) || 'null'));
        if (!formId || key.startsWith(`${prefix}${encodeURIComponent(formId)}:`)) {
          entries.push({ key, label: decodeURIComponent(key.slice(prefix.length).replace(':', ' / ')), credentials });
        }
      } catch { /* Ignore malformed or other-server entries. */ }
    }
    setSaved(entries);
  }, [formId]);

  useEffect(() => {
    let mounted = true;
    queueMicrotask(() => { if (mounted) listSaved(); });
    return () => { mounted = false; request.current?.abort(); controller.current?.dispose(); };
  }, [listSaved, subject]);

  const activate = (loaded: Loaded, credentials: Resume) => {
    if (formId && loaded.state.form_id !== formId) throw new Error('This attempt belongs to a different form.');
    controller.current?.dispose();
    const next = createHttpController({ baseUrl: API_BASE_URL, attemptId: credentials.attempt_id, token: credentials.capability, initialState: loaded.state });
    controller.current = next;
    setActive({ ...loaded, credentials, controller: next });
  };

  const run = async (action: (signal: AbortSignal) => Promise<void>) => {
    if (request.current) return;
    const abort = new AbortController();
    request.current = abort;
    setBusy(true);
    setError(null);
    try { await action(abort.signal); }
    catch (err) {
      if (!abort.signal.aborted) {
        const message = axios.isAxiosError(err) ? err.response?.data?.error?.message : undefined;
        setError(typeof message === 'string' ? message : err instanceof Error ? err.message : 'Request failed.');
      }
    }
    finally { if (request.current === abort) request.current = null; if (!abort.signal.aborted) setBusy(false); }
  };

  const start = () => run(async signal => {
    const path = formId ? `/api/v1/forms/${encodeURIComponent(formId)}/attempts` : '/api/v1/quiz-attempts';
    const created = await post<AttemptCreated>(path, formId ? {} : { subject, count: Number(count) }, { signal });
    activate(created, { base_url: API_BASE_URL, attempt_id: created.id, capability: created.token });
  });

  const resume = (credentials: Resume) => run(async signal => {
    const loaded = await get<Loaded>(`/api/v1/attempts/${encodeURIComponent(credentials.attempt_id)}`, {
      signal, headers: { Authorization: `Bearer ${credentials.capability}` },
    });
    activate(loaded, credentials);
  });

  const download = () => {
    if (!active) return;
    const url = URL.createObjectURL(new Blob([JSON.stringify(active.credentials, null, 2)], { type: 'application/json' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = 'questionair-resume.json';
    link.click();
    URL.revokeObjectURL(url);
  };

  return <section className="space-y-5">
    {error && <p role="alert">{error} Please try again.</p>}
    {!active ? <>
      {!formId && <label className="block">Number of questions
        <input type="number" min={1} max={100} step={1} value={count} onChange={event => setCount(event.target.value)} className="block w-full p-2 border rounded-lg" />
      </label>}
      <button type="button" disabled={busy || (!formId && (!/^\d+$/.test(count) || Number(count) < 1 || Number(count) > 100))} onClick={start} className="w-full bg-blue-500 text-white p-3 rounded-lg disabled:opacity-50">{busy ? 'Loading…' : 'Start a new attempt'}</button>
      {saved.map(item => <div key={item.key} className="flex gap-3 items-center">
        <button type="button" disabled={busy} className="underline" onClick={() => resume(item.credentials)}>Resume {item.label}</button>
        <button type="button" onClick={() => { sessionStorage.removeItem(item.key); listSaved(); }}>Forget</button>
      </div>)}
      <label className="block">Import resume JSON
        <input type="file" accept="application/json,.json" disabled={busy} className="block mt-2" onChange={async event => {
          const file = event.target.files?.[0];
          event.target.value = '';
          if (!file) return;
          try { resume(parseResume(JSON.parse(await file.text()))); }
          catch { setError('Could not read this resume file.'); }
        }} />
      </label>
    </> : <>
      <Questionnaire definition={active.definition} controller={active.controller} />
      <div className="space-y-2 border-t pt-4">
        <p>Save a resume file to return later. Anyone with it can access your saved answers.</p>
        <button type="button" className="underline mr-4" onClick={download}>Download resume JSON</button>
        <button type="button" className="underline mr-4" onClick={() => {
          try { sessionStorage.setItem(keyFor(active.state), JSON.stringify(active.credentials)); listSaved(); }
          catch { setError('Could not remember this attempt. Download a resume file instead.'); }
        }}>Remember this attempt on this device</button>
        <button type="button" className="underline" onClick={() => { sessionStorage.removeItem(keyFor(active.state)); listSaved(); }}>Forget</button>
        {saved.some(item => item.key === keyFor(active.state)) && <p role="status">Remembered for this browser session.</p>}
      </div>
    </>}
    {onFinish && <button type="button" className="underline" onClick={onFinish}>Choose another subject</button>}
  </section>;
}
