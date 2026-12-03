'use client';

import { useEffect, useState } from 'react';
import { getSubjects } from '@/utils/api';

interface SubjectSelectorProps {
  selectedSubject: string | null;
  onSubjectSelect: (subject: string) => void;
}

export function SubjectSelector({ selectedSubject, onSubjectSelect }: SubjectSelectorProps) {
  const [subjects, setSubjects] = useState<string[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const abort = new AbortController();
    getSubjects(abort.signal)
      .then(setSubjects)
      .catch(() => { if (!abort.signal.aborted) setError('Could not load subjects. Please try again.'); })
      .finally(() => { if (!abort.signal.aborted) setIsLoading(false); });
    return () => abort.abort();
  }, [attempt]);

  if (isLoading) return <div role="status">Loading subjects...</div>;
  if (error) return <div role="alert">{error} <button type="button" className="underline" onClick={() => { setError(null); setIsLoading(true); setAttempt(n => n + 1); }}>Retry</button></div>;
  if (subjects.length === 0) return <div role="status">No subjects are available yet. Add questions to the bank, then <button type="button" className="underline" onClick={() => { setIsLoading(true); setAttempt(n => n + 1); }}>retry</button>.</div>;

  return (
    <div className="space-y-2">
      <label htmlFor="subject" className="block text-sm font-medium mb-2">
        Select a subject:
      </label>
      <select
        id="subject"
        value={selectedSubject || ''}
        onChange={(e) => onSubjectSelect(e.target.value)}
        className="w-full p-2 border rounded-lg bg-white"
      >
        <option value="">Choose a subject...</option>
        {subjects.map((subject) => (
          <option key={subject} value={subject}>
            {subject}
          </option>
        ))}
      </select>
    </div>
  );
}