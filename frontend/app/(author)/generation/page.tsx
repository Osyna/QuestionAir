'use client';

import { useCallback, useEffect, useState } from 'react';
import axios from 'axios';
import { api } from '@/utils/api';
import type { components } from '@questionair/react';
import { useAuthorToken } from '@/components/AuthorShell';

type Question = components['schemas']['CandidateQuestion'];
type Candidate = components['schemas']['GenerationCandidate'];
type Batch = components['schemas']['GenerationBatchRecord'];
type BatchPage = components['schemas']['GenerationBatchPage'];

function errorMessage(error: unknown) {
  if (axios.isAxiosError(error)) {
    if (error.response?.status === 409) return 'This batch changed elsewhere. Reload the batch before applying your changes.';
    return error.response?.data?.error?.message || 'Request failed. Please try again.';
  }
  return 'Request failed. Please try again.';
}

function CandidateEditor({ candidate, disabled, selected, onSelect, onSave, onDirty }: { candidate: Candidate; disabled: boolean; selected: boolean; onSelect: (checked: boolean) => void; onSave: (question: Question, state: Candidate['state']) => void; onDirty: () => void }) {
  const [question, setQuestion] = useState(candidate.question);
  const [choices, setChoices] = useState(JSON.stringify(candidate.question.choices, null, 2));
  const [keywords, setKeywords] = useState(JSON.stringify(candidate.question.keywords));
  const [answers, setAnswers] = useState(JSON.stringify(candidate.question.answers));
  const [error, setError] = useState('');
  function save(state: Candidate['state']) {
    try {
      const parsed: unknown = JSON.parse(choices);
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed) || Object.values(parsed).some(value => typeof value !== 'string')) throw new Error();
      const parsedKeywords: unknown = JSON.parse(keywords);
      const parsedAnswers: unknown = JSON.parse(answers);
      if (!Array.isArray(parsedKeywords) || !parsedKeywords.every(value => typeof value === 'string') || !Array.isArray(parsedAnswers) || !parsedAnswers.every(value => typeof value === 'string')) throw new Error();
      setError('');
      onSave({ ...question, choices: parsed as Record<string, string>, keywords: parsedKeywords, answers: parsedAnswers }, state);
    } catch { setError('Choices must be a JSON object; keywords and answer keys must be JSON arrays of strings.'); }
  }
  return <fieldset className="space-y-3 border-t py-5" disabled={disabled} onChange={event => { const target = event.nativeEvent.target; if (!(target instanceof HTMLInputElement) || target.type !== 'checkbox') onDirty(); }}>
    <legend className="font-semibold">{candidate.question.question_id} ({candidate.state})</legend>
    <label className="block"><input type="checkbox" checked={selected} disabled={disabled || candidate.state === 'rejected'} onChange={e => onSelect(e.target.checked)} /> Select candidate {candidate.question.question_id}</label>
    <label className="block">Question ID <input className="block w-full border p-2" value={question.question_id} onChange={e => setQuestion({ ...question, question_id: e.target.value })} /></label>
    <label className="block">Subject <input className="block w-full border p-2" value={question.subject} onChange={e => setQuestion({ ...question, subject: e.target.value })} /></label>
    <label className="block">Question text <textarea className="block w-full border p-2" value={question.question_text} onChange={e => setQuestion({ ...question, question_text: e.target.value })} /></label>
    <label className="block">Question type <input className="block w-full border p-2" value={question.question_type} onChange={e => setQuestion({ ...question, question_type: e.target.value })} /></label>
    <label className="block">Keywords (JSON array) <input className="block w-full border p-2" value={keywords} onChange={e => setKeywords(e.target.value)} /></label>
    <label className="block">Choices (JSON object) <textarea className="block w-full border p-2 font-mono" rows={5} value={choices} onChange={e => setChoices(e.target.value)} /></label>
    <label className="block">Answer keys (JSON array) <input className="block w-full border p-2" value={answers} onChange={e => setAnswers(e.target.value)} /></label>
    {error && <p role="alert">{error}</p>}
    <div className="flex flex-wrap gap-2"><button className="border px-4 py-2" type="button" onClick={() => save(candidate.state)}>Save candidate</button><button className="border px-4 py-2" type="button" onClick={() => save(candidate.state === 'pending' ? 'rejected' : 'pending')}>{candidate.state === 'pending' ? 'Reject candidate' : 'Restore candidate'}</button></div>
  </fieldset>;
}

export default function GenerationPage() {
  const token = useAuthorToken();
  const config = useCallback((signal?: AbortSignal) => ({ headers: { Authorization: `Bearer ${token}` }, signal }), [token]);
  const [history, setHistory] = useState<(string | null)[]>([null]);
  const [batches, setBatches] = useState<BatchPage | null>(null);
  const [batch, setBatch] = useState<Batch | null>(null);
  const [selected, setSelected] = useState<string[]>([]);
  const [dirty, setDirty] = useState<string[]>([]);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [loadingBatch, setLoadingBatch] = useState(false);
  const [editorVersion, setEditorVersion] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const after = history[history.length - 1];
    api.get<BatchPage>('/api/v1/generation-batches', { ...config(controller.signal), params: { limit: 25, ...(after ? { after } : {}) } }).then(r => setBatches(r.data)).catch(e => { if (!axios.isCancel(e)) setError(errorMessage(e)); });
    return () => controller.abort();
  }, [config, history]);
  async function load(id: string) {
    setError(''); setNotice(''); setLoadingBatch(true);
    try { const result = await api.get<Batch>(`/api/v1/generation-batches/${encodeURIComponent(id)}`, config()); setBatch(result.data); setSelected([]); setDirty([]); setEditorVersion(v => v + 1); }
    catch (e) { setError(errorMessage(e)); } finally { setLoadingBatch(false); }
  }
  async function save(candidate: Candidate, question: Question, state: Candidate['state']) {
    if (!batch || busy) return;
    setBusy(true); setError(''); setNotice('');
    try {
      const result = await api.patch<Batch>(`/api/v1/generation-batches/${encodeURIComponent(batch.id)}/candidates/${encodeURIComponent(candidate.id)}`, { version: batch.version, question, state }, config());
      setBatch(result.data); setDirty(ids => ids.filter(id => id !== candidate.id)); if (state === 'rejected') setSelected(ids => ids.filter(id => id !== candidate.id)); setNotice('Candidate saved.');
    } catch (e) { setError(errorMessage(e)); } finally { setBusy(false); }
  }
  async function accept() {
    if (!batch || busy || !selected.length || dirty.length) return;
    setBusy(true); setError(''); setNotice('');
    try {
      const result = await api.post<Batch>(`/api/v1/generation-batches/${encodeURIComponent(batch.id)}/acceptance`, { version: batch.version, candidate_ids: selected }, config());
      setBatch(result.data); setNotice('Batch accepted');
    } catch (e) { setError(errorMessage(e)); } finally { setBusy(false); }
  }
  return <main className="mx-auto max-w-5xl space-y-8 p-6">
    <header><h1 className="text-3xl font-bold">Generation review</h1><p>Review staged candidates before adding them to the question bank. Generate batches with the command-line tool.</p></header>
    {error && <p role="alert" className="text-red-700">{error}</p>}{notice && <p role="status">{notice}</p>}
    <section><h2 className="text-xl font-semibold">Batches</h2>{!batches ? <p>Loading batches...</p> : !batches.items.length ? <p>No staged batches. Generate a review batch using the CLI.</p> : <ul className="divide-y">{batches.items.map(item => <li className="py-3" key={item.id}><button className="text-left underline" disabled={loadingBatch || busy} onClick={() => load(item.id)}>{item.id} ({item.state}, {item.metadata.model})</button></li>)}</ul>}
      <div className="flex gap-2"><button className="border px-4 py-2" disabled={history.length === 1 || !batches} onClick={() => { setBatches(null); setHistory(h => h.slice(0, -1)); }}>Previous batches</button><button className="border px-4 py-2" disabled={!batches?.next_cursor} onClick={() => { if (batches?.next_cursor) { const cursor = batches.next_cursor; setBatches(null); setHistory(h => [...h, cursor]); } }}>Next batches</button></div>
    </section>
    {loadingBatch && <p role="status">Loading batch...</p>}
    {batch && <section><div className="flex flex-wrap items-center justify-between gap-3"><h2 className="text-xl font-semibold">Batch {batch.id}</h2><button className="border px-4 py-2" disabled={busy || loadingBatch} onClick={() => load(batch.id)}>Reload batch</button></div>
      <p>State: {batch.state}. Version: {batch.version}. Model: {batch.metadata.model}. Language: {batch.metadata.language}.</p>
      {batch.state === 'accepted' && <p>Accepted question IDs: {Object.values(batch.metadata.accepted_uids || {}).join(', ')}</p>}
      {batch.candidates.map(candidate => <CandidateEditor key={`${batch.id}:${candidate.id}:${editorVersion}`} candidate={candidate} disabled={busy || batch.state === 'accepted'} selected={selected.includes(candidate.id)} onDirty={() => setDirty(ids => ids.includes(candidate.id) ? ids : [...ids, candidate.id])} onSelect={checked => setSelected(ids => checked ? [...ids, candidate.id] : ids.filter(id => id !== candidate.id))} onSave={(question, state) => save(candidate, question, state)} />)}
      {batch.state === 'pending' && <>{dirty.length > 0 && <p>Save your candidate edits before accepting the batch.</p>}<button className="border px-4 py-2" disabled={busy || !selected.length || dirty.length > 0} onClick={accept}>Accept selected</button></>}
    </section>}
  </main>;
}
