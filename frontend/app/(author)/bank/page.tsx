'use client';

import { useCallback, useEffect, useState } from 'react';
import axios from 'axios';
import { api } from '@/utils/api';
import type { components } from '@questionair/react';
import { useAuthorToken } from '@/components/AuthorShell';

type Question = components['schemas']['BankQuestion'];
type Recipe = components['schemas']['Recipe'];
type Page<T> = { items: T[]; next_cursor: string | null };

function message(error: unknown) {
  if (axios.isAxiosError(error)) return error.response?.data?.error?.message || 'Request failed. Please try again.';
  return 'Request failed. Please try again.';
}

export default function BankPage() {
  const token = useAuthorToken();
  const [query, setQuery] = useState('');
  const [subject, setSubject] = useState('');
  const [tags, setTags] = useState<string[]>([]);
  const [subjects, setSubjects] = useState<string[]>([]);
  const [availableTags, setAvailableTags] = useState<string[]>([]);
  const [subjectCursor, setSubjectCursor] = useState<string | null>(null);
  const [tagCursor, setTagCursor] = useState<string | null>(null);
  const [loadingFacet, setLoadingFacet] = useState(false);
  const [results, setResults] = useState<Page<Question> | null>(null);
  const [filters, setFilters] = useState({ query: '', subject: '', tags: [] as string[] });
  const [history, setHistory] = useState<(string | null)[]>([null]);
  const [recipes, setRecipes] = useState<Page<Recipe> | null>(null);
  const [recipeHistory, setRecipeHistory] = useState<(string | null)[]>([null]);
  const [id, setId] = useState('');
  const [title, setTitle] = useState('');
  const [count, setCount] = useState(5);
  const [seed, setSeed] = useState(0);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const config = useCallback((signal?: AbortSignal) => ({ headers: { Authorization: `Bearer ${token}` }, signal }), [token]);

  useEffect(() => {
    const controller = new AbortController();
    Promise.all([api.get<Page<string>>('/api/v1/subjects', config(controller.signal)), api.get<Page<string>>('/api/v1/tags', config(controller.signal))])
      .then(([s, t]) => { setSubjects(s.data.items); setSubjectCursor(s.data.next_cursor); setAvailableTags(t.data.items); setTagCursor(t.data.next_cursor); })
      .catch(e => { if (!axios.isCancel(e)) setError(message(e)); });
    return () => controller.abort();
  }, [config]);
  useEffect(() => {
    const controller = new AbortController();
    const params = new URLSearchParams({ q: filters.query, limit: '25' });
    if (filters.subject) params.set('subject', filters.subject);
    filters.tags.forEach(tag => params.append('tag', tag));
    const cursor = history[history.length - 1];
    if (cursor) params.set('after', cursor);
    api.get<Page<Question>>(`/api/v1/questions?${params}`, config(controller.signal)).then(r => setResults(r.data)).catch(e => { if (!axios.isCancel(e)) setError(message(e)); });
    return () => controller.abort();
  }, [config, filters, history]);
  useEffect(() => {
    const controller = new AbortController();
    const cursor = recipeHistory[recipeHistory.length - 1];
    api.get<Page<Recipe>>('/api/v1/recipes', { ...config(controller.signal), params: { limit: 25, ...(cursor ? { after: cursor } : {}) } }).then(r => setRecipes(r.data)).catch(e => { if (!axios.isCancel(e)) setError(message(e)); });
    return () => controller.abort();
  }, [config, recipeHistory]);

  async function loadMoreFacet(facet: 'subjects' | 'tags', cursor: string) {
    setLoadingFacet(true);
    setError('');
    try {
      const { data } = await api.get<Page<string>>(`/api/v1/${facet}`, { ...config(), params: { cursor } });
      if (facet === 'subjects') { setSubjects(current => [...current, ...data.items]); setSubjectCursor(data.next_cursor); }
      else { setAvailableTags(current => [...current, ...data.items]); setTagCursor(data.next_cursor); }
    } catch (e) { setError(message(e)); } finally { setLoadingFacet(false); }
  }

  async function saveRecipe(event: React.FormEvent) {
    event.preventDefault(); setError(''); setNotice(''); setBusy(true);
    try {
      const recipe = { id, title, query, subject: subject || null, tags, count, seed };
      await api.post('/api/v1/recipes', recipe, config());
      setRecipes(current => current ? { ...current, items: [...current.items.filter(item => item.id !== id), recipe] } : { items: [recipe], next_cursor: null });
      setNotice('Recipe saved.');
    } catch (e) { setError(message(e)); } finally { setBusy(false); }
  }
  async function createDraft(recipeId: string) {
    setError(''); setNotice(''); setBusy(true);
    try {
      const result = await api.post<{ form_id: string; revision: string }>(`/api/v1/recipes/${encodeURIComponent(recipeId)}/drafts`, {}, config());
      setNotice(`Draft created: ${result.data.form_id}, revision ${result.data.revision}. Open it in the builder to review and publish.`);
    } catch (e) { setError(message(e)); } finally { setBusy(false); }
  }
  return <main className="mx-auto max-w-5xl space-y-8 p-6">
    <header><h1 className="text-3xl font-bold">Question bank</h1><p>Search questions and save reproducible selections as recipes.</p></header>
    {error && <p role="alert" className="text-red-700">{error}</p>}{notice && <p role="status">{notice}</p>}
    <form className="space-y-4" onSubmit={event => { event.preventDefault(); setError(''); setResults(null); setHistory([null]); setFilters({ query, subject, tags }); }}>
      <label className="block">Search questions <input className="block w-full border p-2" value={query} maxLength={256} onChange={e => setQuery(e.target.value)} /></label>
      <label className="block">Subject <select className="block border p-2" value={subject} onChange={e => setSubject(e.target.value)}><option value="">All subjects</option>{subjects.map(s => <option key={s}>{s}</option>)}</select></label>
      {subjectCursor && <button type="button" className="border px-4 py-2" disabled={loadingFacet} onClick={() => loadMoreFacet('subjects', subjectCursor)}>Load more subjects</button>}
      <fieldset><legend>Tags (match any)</legend><div className="flex flex-wrap gap-3">{availableTags.map(tag => <label key={tag}><input type="checkbox" checked={tags.includes(tag)} onChange={e => setTags(e.target.checked ? [...tags, tag] : tags.filter(t => t !== tag))} /> {tag}</label>)}</div></fieldset>
      {tagCursor && <button type="button" className="border px-4 py-2" disabled={loadingFacet} onClick={() => loadMoreFacet('tags', tagCursor)}>Load more tags</button>}
      <button className="border px-4 py-2" type="submit">Search</button>
    </form>
    <section aria-labelledby="questions-heading"><h2 id="questions-heading" className="text-xl font-semibold">Questions</h2>
      {!results ? <p>Loading questions...</p> : results.items.length === 0 ? <p>No questions match. Change the filters and search again.</p> : <ul className="divide-y">{results.items.map(question => <li className="py-3" key={question.uid}><p>{question.question_text}</p><p>{question.subject}{question.keywords.length ? ` · ${question.keywords.join(', ')}` : ''}</p></li>)}</ul>}
      <div className="flex gap-2"><button className="border px-4 py-2" disabled={history.length === 1 || !results} onClick={() => { setResults(null); setHistory(h => h.slice(0, -1)); }}>Previous questions</button><button className="border px-4 py-2" disabled={!results?.next_cursor} onClick={() => { if (results?.next_cursor) { const cursor = results.next_cursor; setResults(null); setHistory(h => [...h, cursor]); } }}>Next questions</button></div>
    </section>
    <section><h2 className="text-xl font-semibold">Save recipe</h2><form onSubmit={saveRecipe} className="space-y-3">
      <label className="block">Recipe ID <input className="block w-full border p-2" value={id} onChange={e => setId(e.target.value)} required pattern="[A-Za-z][A-Za-z0-9_-]{0,63}" /></label>
      <label className="block">Recipe title <input className="block w-full border p-2" value={title} onChange={e => setTitle(e.target.value)} required /></label>
      <label className="block">Question count <input className="block border p-2" type="number" min="1" max="100" value={count} onChange={e => setCount(Number(e.target.value))} required /></label>
      <label className="block">Seed <input className="block border p-2" type="number" step="1" value={seed} onChange={e => setSeed(Number(e.target.value))} required /></label>
      <p>The current search, subject and tags will be saved.</p><button disabled={busy} className="border px-4 py-2">Save recipe</button>
    </form></section>
    <section><h2 className="text-xl font-semibold">Saved recipes</h2>{!recipes ? <p>Loading recipes...</p> : !recipes.items.length ? <p>No saved recipes yet.</p> : <ul className="divide-y">{recipes.items.map(recipe => <li className="flex flex-wrap items-center justify-between gap-3 py-3" key={recipe.id}><span>{recipe.title} ({recipe.id})</span><button className="border px-4 py-2" disabled={busy} onClick={() => createDraft(recipe.id)}>Create draft</button></li>)}</ul>}
      <div className="flex gap-2"><button className="border px-4 py-2" disabled={recipeHistory.length === 1} onClick={() => setRecipeHistory(h => h.slice(0, -1))}>Previous recipes</button><button className="border px-4 py-2" disabled={!recipes?.next_cursor} onClick={() => recipes?.next_cursor && setRecipeHistory(h => [...h, recipes.next_cursor])}>Next recipes</button></div>
    </section>
  </main>;
}
