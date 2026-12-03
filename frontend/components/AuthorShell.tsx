'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { createContext, useContext, useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { api } from '@/utils/api';

const Author = createContext('');
export const useAuthorToken = () => useContext(Author);
const sections = { Builder: '/builder', Bank: '/bank', Generation: '/generation', Results: '/results' };

export function AuthorShell({ children }: { children: ReactNode }) {
  const path = usePathname();
  const [token, setToken] = useState('');
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const active = useRef<AbortController | null>(null);
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => () => active.current?.abort(), []);
  async function unlock(event: FormEvent) {
    event.preventDefault();
    const value = input.current?.value;
    if (!value || active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setPending(true); setError('');
    try {
      await api.get('/api/v1/forms', { params: { limit: 1 }, headers: { Authorization: `Bearer ${value}` }, signal: controller.signal });
      setToken(value);
    } catch {
      if (!controller.signal.aborted) { setError('Could not unlock the workspace. Check the token and API connection.'); input.current?.focus(); }
    } finally { active.current = null; if (!controller.signal.aborted) setPending(false); }
  }
  return <div className="workbench"><header className="workbench-bar"><Link href="/">QuestionAir</Link><nav aria-label="Author workspace">{Object.entries(sections).map(([name, url]) => <Link aria-current={path === url ? 'page' : undefined} key={url} href={url}>{name}</Link>)}</nav>{token && <button onClick={() => setToken('')}>Lock workspace</button>}</header>
    {token ? <Author.Provider value={token}>{children}</Author.Provider> : <main className="workbench-gate"><h1>Author workspace</h1><p>Unlock this tab to manage questionnaires, review questions and export responses. Reloading locks the workspace.</p><form onSubmit={unlock}><label htmlFor="admin-token">Admin token</label><input id="admin-token" ref={input} type="password" required autoComplete="off" spellCheck={false} /><button type="submit" disabled={pending}>{pending ? 'Checking token…' : 'Unlock workspace'}</button>{error && <p role="alert">{error}</p>}</form></main>}
  </div>;
}
