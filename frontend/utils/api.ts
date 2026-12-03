import axios, { type AxiosRequestConfig } from 'axios';
import type { components } from '@questionair/react';

export const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ||
  (typeof window === 'undefined' ? '' : `${window.location.protocol}//${window.location.hostname}:8000`);

export const api = axios.create({ baseURL: API_BASE_URL, timeout: 15_000 });
export const get = async <T>(path: string, config?: AxiosRequestConfig): Promise<T> =>
  (await api.get<T>(path, config)).data;
export const post = async <T>(path: string, body?: unknown, config?: AxiosRequestConfig): Promise<T> =>
  (await api.post<T>(path, body, config)).data;

export const getSubjects = async (signal?: AbortSignal): Promise<string[]> => {
  const subjects: string[] = [];
  let cursor: string | null = null;
  do {
    const page: components['schemas']['FacetPage'] = await get('/api/v1/subjects', {
      signal, params: { cursor: cursor ?? undefined, limit: 100 },
    });
    subjects.push(...page.items);
    cursor = page.next_cursor;
  } while (cursor !== null);
  return subjects;
};
