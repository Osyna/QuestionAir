import axios from 'axios';
import { useSyncExternalStore } from 'react';
import type { components } from './contracts.js';

export type State = components['schemas']['AttemptState'];
export type PublicDefinition = components['schemas']['PublicDefinition'];
export type PublicField = components['schemas']['PublicField'];
export type AttemptCreated = components['schemas']['AttemptCreated'];
export type AttemptRead = components['schemas']['AttemptRead'];

export interface QuestionnaireController {
  getState(): State;
  subscribe(listener: () => void): () => void;
  submit(fieldId: string, value: unknown): Promise<State>;
  revise(fieldId: string, value: unknown): Promise<State>;
  skip(fieldId: string): Promise<State>;
  previous(): Promise<State>;
  finalize(): Promise<State>;
  refresh?(signal?: AbortSignal): Promise<State>;
  dispose(): void;
}

export type QuestionnaireAction =
  | { operation: 'submit' | 'revise'; field_id: string; value: unknown }
  | { operation: 'skip'; field_id: string }
  | { operation: 'previous' | 'finalize' };

export function useQuestionnaire(controller: QuestionnaireController): State {
  return useSyncExternalStore(controller.subscribe, controller.getState, controller.getState);
}

function createStore({ initialState, dispatch }: {
  initialState: State;
  dispatch: (action: QuestionnaireAction, state: State) => Promise<State>;
}): QuestionnaireController & { replaceState(state: State): void } {
  let state = initialState;
  let disposed = false;
  let pending = false;
  const listeners = new Set<() => void>();
  const replaceState = (next: State) => {
    if (disposed) return;
    state = next;
    listeners.forEach(listener => listener());
  };
  const mutate = async (action: QuestionnaireAction) => {
    if (disposed) throw new Error('Controller is disposed');
    if (pending) throw new Error('A request is already in progress');
    pending = true;
    try {
      const next = await dispatch(action, state);
      replaceState(next);
      return next;
    } finally {
      pending = false;
    }
  };
  return {
    replaceState,
    getState: () => state,
    subscribe: listener => { listeners.add(listener); return () => { listeners.delete(listener); }; },
    submit: (field_id, value) => mutate({ operation: 'submit', field_id, value }),
    revise: (field_id, value) => mutate({ operation: 'revise', field_id, value }),
    skip: field_id => mutate({ operation: 'skip', field_id }),
    previous: () => mutate({ operation: 'previous' }),
    finalize: () => mutate({ operation: 'finalize' }),
    dispose: () => { disposed = true; listeners.clear(); },
  };
}
export function createControlledController(options: {
  initialState: State;
  dispatch: (action: QuestionnaireAction, state: State) => Promise<State>;
}): QuestionnaireController {
  return createStore(options);
}


export function createHttpController({ baseUrl, attemptId, token, initialState, kind = 'attempt' }: {
  baseUrl: string;
  attemptId: string;
  token: string;
  initialState: State;
  kind?: 'attempt' | 'preview';
}): QuestionnaireController & { refresh(signal?: AbortSignal): Promise<State> } {
  const api = axios.create({ baseURL: baseUrl, timeout: 15000, headers: { Authorization: `Bearer ${token}` } });
  const path = `/api/v1/${kind === 'preview' ? 'previews' : 'attempts'}/${encodeURIComponent(attemptId)}`;
  const abort = new AbortController();
  const controller = createStore({
    initialState,
    dispatch: async (action, state) => {
      if (action.operation === 'previous') {
        return (await api.post<State>(`${path}/navigation`, { version: state.version, direction: 'previous' }, { signal: abort.signal })).data;
      }
      if (action.operation === 'finalize') {
        return (await api.post<State>(`${path}/submission`, { version: state.version }, { signal: abort.signal })).data;
      }
      const request = { ...action, version: state.version };
      const config = { signal: abort.signal };
      return (kind === 'preview'
        ? await api.post<State>(`${path}/answers`, request, config)
        : await api.put<State>(`${path}/answers`, request, config)).data;
    },
  });
  let disposed = false;
  return {
    ...controller,
    refresh: async signal => {
      if (disposed) throw new Error('Controller is disposed');
      const response = await api.get<{ state: State }>(path, { signal: signal ? AbortSignal.any([signal, abort.signal]) : abort.signal });
      if (response.data.state.version >= controller.getState().version) {
        controller.replaceState(response.data.state);
      }
      return controller.getState();
    },
    dispose: () => { disposed = true; abort.abort(); controller.dispose(); },
  };
}
