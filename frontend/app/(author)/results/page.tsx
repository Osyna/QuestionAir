'use client';

import { useEffect, useState } from 'react';
import type { components } from '@questionair/react';
import { useAuthorToken } from '@/components/AuthorShell';
import { api, get } from '@/utils/api';

type FormRow = components['schemas']['FormRevision'];
type FormPage = components['schemas']['FormRevisionPage'];
type ResultPage = components['schemas']['ResultsPage'];
type Analytics = components['schemas']['FormAnalytics'];

const percent = (value: number | null) => value === null ? '—' : `${(value * 100).toFixed(1).replace(/\.0$/, '')}%`;
const button = 'rounded border border-blue-700 px-3 py-2 text-blue-800 hover:bg-blue-50 disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-offset-2';
const input = 'rounded border border-gray-400 bg-white px-3 py-2';

export default function ResultsPage() {
  const token = useAuthorToken();
  const [forms, setForms] = useState<FormRow[]>([]);
  const [formCursor, setFormCursor] = useState<string | null>(null);
  const [formId, setFormId] = useState('');
  const [revision, setRevision] = useState('');
  const [cursors, setCursors] = useState<(string | null)[]>([null]);
  const [page, setPage] = useState<ResultPage | null>(null);
  const [analytics, setAnalytics] = useState<Analytics | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [confirmId, setConfirmId] = useState<string | null>(null);
  const [refresh, setRefresh] = useState(0);
  const headers = { Authorization: `Bearer ${token}` };

  useEffect(() => {
    const controller = new AbortController();
    async function loadForms() {
      try {
        const result = await get<FormPage>('/api/v1/forms', { headers: { Authorization: `Bearer ${token}` }, params: { cursor: formCursor, limit: 100 }, signal: controller.signal });
        setForms(previous => formCursor ? [...previous, ...result.items] : result.items);
        if (result.next_cursor) setFormCursor(result.next_cursor);
      } catch {
        if (!controller.signal.aborted) setError('Could not load forms. Reload the page to try again.');
      }
    }
    void loadForms();
    return () => controller.abort();
  }, [token, formCursor]);

  useEffect(() => {
    if (!formId) return;
    const controller = new AbortController();
    const params = { revision: revision || undefined };
    Promise.all([
      get<ResultPage>(`/api/v1/forms/${encodeURIComponent(formId)}/results`, { headers: { Authorization: `Bearer ${token}` }, params: { ...params, after: cursors[cursors.length - 1] || undefined }, signal: controller.signal }),
      get<Analytics>(`/api/v1/forms/${encodeURIComponent(formId)}/analytics`, { headers: { Authorization: `Bearer ${token}` }, params, signal: controller.signal }),
    ]).then(([results, summary]) => { setPage(results); setAnalytics(summary); }).catch(() => {
      if (!controller.signal.aborted) setError('Could not load results. Try again.');
    }).finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [token, formId, revision, cursors, refresh]);

  function prepareLoad(selected = true) {
    setPage(null);
    setAnalytics(null);
    setError('');
    setLoading(selected);
  }

  async function exportFile(format: 'csv' | 'jsonl') {
    setBusy(true); setError('');
    try {
      const response = await api.get<Blob>(`/api/v1/forms/${encodeURIComponent(formId)}/exports`, { headers, params: { format, revision: revision || undefined }, responseType: 'blob' });
      const url = URL.createObjectURL(response.data);
      const link = document.createElement('a');
      link.href = url; link.download = `responses.${format}`; link.click();
      URL.revokeObjectURL(url);
    } catch { setError('Export failed. Try again.'); }
    finally { setBusy(false); }
  }

  async function deleteAttempt() {
    if (!confirmId) return;
    setBusy(true); setError('');
    try {
      await api.delete(`/api/v1/attempts/${encodeURIComponent(confirmId)}`, { headers });
      setConfirmId(null); prepareLoad(); setCursors([null]); setRefresh(value => value + 1);
    } catch { setError('Deletion could not be confirmed. Refresh results before trying again.'); }
    finally { setBusy(false); }
  }

  const uniqueForms = [...new Map(forms.map(form => [form.form_id, form])).values()];
  const revisions = forms.filter(form => form.form_id === formId);
  return (
    <main className="mx-auto max-w-5xl space-y-8 p-6 sm:p-8">
      <header><h1 className="text-3xl font-bold">Results</h1><p className="mt-2 text-gray-700">Review terminal attempts and export responses for a form.</p></header>
      <section aria-label="Report filters" className="flex flex-wrap items-end gap-4">
        <label className="grid gap-1 font-medium">Form<select className={input} value={formId} onChange={event => { prepareLoad(Boolean(event.target.value)); setFormId(event.target.value); setRevision(''); setCursors([null]); setConfirmId(null); }}><option value="">Select a form</option>{uniqueForms.map(form => <option key={form.form_id} value={form.form_id}>{form.document.title} ({form.form_id})</option>)}</select></label>
        <label className="grid gap-1 font-medium">Revision<select className={input} value={revision} disabled={!formId} onChange={event => { prepareLoad(); setRevision(event.target.value); setCursors([null]); setConfirmId(null); }}><option value="">All revisions</option>{revisions.map(form => <option key={form.revision} value={form.revision}>{form.revision} ({form.state})</option>)}</select></label>
      </section>
      {error && <div role="alert" className="space-x-3 text-red-800"><span>{error}</span>{formId && <button className={button} onClick={() => { prepareLoad(); setRefresh(value => value + 1); }}>Retry</button>}</div>}
      {loading && <p role="status">Loading results…</p>}
      {analytics && <section aria-labelledby="summary-heading" className="space-y-4"><h2 id="summary-heading" className="text-xl font-semibold">Analytics</h2>
        <dl className="flex flex-wrap gap-x-8 gap-y-3"><div><dt>Active</dt><dd className="font-semibold">{analytics.counts.active}</dd></div><div><dt>Submitted</dt><dd className="font-semibold">{analytics.counts.submitted}</dd></div><div><dt>Expired</dt><dd className="font-semibold">{analytics.counts.expired}</dd></div><div><dt>Completion rate</dt><dd className="font-semibold">{percent(analytics.completion_rate)}</dd></div><div><dt>Mean score</dt><dd className="font-semibold">{analytics.mean_percentage === null ? '—' : `${analytics.mean_percentage.toFixed(1).replace(/\.0$/, '')}%`}</dd></div></dl>
        <h3 className="font-semibold">Score distribution</h3><ul className="flex flex-wrap gap-x-6 gap-y-1">{analytics.score_histogram.map((count, index) => <li key={index}>{index * 20}–{(index + 1) * 20}{index === 4 ? '%' : '% (exclusive upper bound)'}: {count}</li>)}</ul>
        <h3 className="font-semibold">Field responses</h3><div className="overflow-x-auto"><table className="w-full text-left"><thead><tr><th>Field</th><th>Responses</th><th>Scored</th><th>Correct</th><th>Accuracy</th></tr></thead><tbody>{Object.entries(analytics.fields).map(([id, field]) => <tr key={id} className="border-t"><th scope="row" className="py-2 pr-4 font-normal">{id}</th><td>{field.responses}</td><td>{field.scored}</td><td>{field.correct}</td><td>{percent(field.accuracy)}</td></tr>)}</tbody></table></div>{!Object.keys(analytics.fields).length && <p>No field responses yet.</p>}
      </section>}
      {page && <section aria-labelledby="attempts-heading" className="space-y-4"><div className="flex flex-wrap items-center justify-between gap-3"><h2 id="attempts-heading" className="text-xl font-semibold">Terminal attempts</h2><div className="flex gap-2"><button className={button} disabled={busy} onClick={() => void exportFile('csv')}>Export CSV</button><button className={button} disabled={busy} onClick={() => void exportFile('jsonl')}>Export JSONL</button></div></div>
        {!page.items.length ? <p>No terminal attempts found.</p> : <div className="overflow-x-auto"><table className="w-full text-left"><thead><tr><th>Attempt ID</th><th>Status</th><th>Revision</th><th>Created</th><th>Score</th><th><span className="sr-only">Actions</span></th></tr></thead><tbody>{page.items.map(item => <tr key={item.id} className="border-t"><th scope="row" className="py-3 pr-4 font-normal">{item.id}</th><td>{item.status}</td><td className="max-w-40 truncate" title={item.revision}>{item.revision}</td><td>{item.created_at}</td><td>{item.result ? `${item.result.earned} / ${item.result.possible}` : '—'}</td><td><button className={button} disabled={busy} aria-label={`Delete ${item.id}`} onClick={() => setConfirmId(item.id)}>Delete</button></td></tr>)}</tbody></table></div>}
        {confirmId && <div role="alert" className="space-y-3 rounded border border-red-700 p-4"><p>Delete attempt {confirmId}? This permanently removes its answers and result.</p><div className="flex gap-2"><button className={button} disabled={busy} onClick={() => void deleteAttempt()}>Confirm deletion</button><button className={button} disabled={busy} onClick={() => setConfirmId(null)}>Cancel</button></div></div>}
        <nav aria-label="Result pages" className="flex items-center gap-3"><button className={button} disabled={cursors.length === 1} onClick={() => { prepareLoad(); setCursors(previous => previous.slice(0, -1)); }}>Previous page</button><span>Page {cursors.length}</span><button className={button} disabled={!page.next_cursor} onClick={() => { if (page.next_cursor) { prepareLoad(); setCursors(previous => [...previous, page.next_cursor]); } }}>Next page</button></nav>
      </section>}
    </main>
  );
}
