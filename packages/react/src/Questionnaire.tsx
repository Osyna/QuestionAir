'use client';

import { memo, useEffect, useId, useRef, useState, type ComponentType, type CSSProperties, type FormEvent } from 'react';
import type { PublicDefinition, PublicField, QuestionnaireController } from './useQuestionnaire.js';
import { useQuestionnaire } from './useQuestionnaire.js';

const messages = {
  en: { next: 'Next', previous: 'Previous', skip: 'Skip', review: 'Review your answers', submit: 'Submit answers', edit: 'Back to questions', complete: 'Response submitted', expired: 'Time expired', add: 'Add item', remove: 'Remove item', item: 'Item', optional: 'Optional', yes: 'Yes', no: 'No', required: 'Enter an answer before continuing.', invalid: 'Check your answer and try again.', conflict: 'This attempt changed elsewhere. Reload it before trying again.', network: 'Could not save your answer. Check your connection and try again.', unsupported: 'This question type is not supported.', progress: 'answered of currently visible questions', score: 'Score', passed: 'Passed', failed: 'Not passed', correct: 'Correct answers', retry: 'Reload attempt', empty: 'No answer' },
  fr: { next: 'Suivant', previous: 'Précédent', skip: 'Passer', review: 'Vérifiez vos réponses', submit: 'Envoyer les réponses', edit: 'Retour aux questions', complete: 'Réponse envoyée', expired: 'Temps écoulé', add: 'Ajouter un élément', remove: 'Supprimer', item: 'Élément', optional: 'Facultatif', yes: 'Oui', no: 'Non', required: 'Saisissez une réponse avant de continuer.', invalid: 'Vérifiez votre réponse et réessayez.', conflict: 'Cette tentative a changé ailleurs. Rechargez-la avant de réessayer.', network: 'Impossible d’enregistrer votre réponse. Vérifiez votre connexion et réessayez.', unsupported: 'Ce type de question n’est pas pris en charge.', progress: 'réponses parmi les questions actuellement visibles', score: 'Score', passed: 'Réussi', failed: 'Non réussi', correct: 'Réponses correctes', retry: 'Recharger la tentative', empty: 'Sans réponse' },
} as const;
type Messages = (typeof messages)['en'] | (typeof messages)['fr'];
type CustomProps = { field: PublicField; value: unknown; onChange: (value: unknown) => void; disabled: boolean; id: string };
export type QuestionnaireProps = { definition: PublicDefinition; controller: QuestionnaireController; components?: Record<string, ComponentType<CustomProps>>; locale?: string; theme?: CSSProperties & { [key: `--qa-${string}`]: string | number } };

const pendingDrafts = new WeakMap<QuestionnaireController, Map<string, unknown>>();

function errorMessage(error: unknown, t: Messages): string {
  const e = error as { response?: { status?: number; data?: { error?: { code?: string } } }; code?: string };
  const code = e?.response?.data?.error?.code ?? e?.code;
  if (e?.response?.status === 409 || code === 'state_conflict' || code === 'revision_conflict') return t.conflict;
  if (code === 'missing_answer') return t.required;
  if (code === 'invalid_answer' || code === 'unknown_field' || e?.response?.status === 422) return t.invalid;
  return t.network;
}

function displayValue(value: unknown, field: PublicField, t: Messages): string {
  if (value === undefined || value === null) return t.empty;
  if (Array.isArray(value)) return value.map(v => typeof v === 'object' && v !== null ? Object.entries(v).map(([k, x]) => `${k}: ${String(x)}`).join(', ') : field.choices?.find(c => c.value === v)?.label ?? String(v)).join('; ') || t.empty;
  if (typeof value === 'boolean') return value ? t.yes : t.no;
  return field.choices?.find(c => c.value === value)?.label ?? String(value);
}

const FieldControl = memo(function FieldControl({ field, value, onChange, disabled, components, t, id }: { field: PublicField; value: unknown; onChange: (value: unknown) => void; disabled: boolean; components?: QuestionnaireProps['components']; t: Messages; id: string }) {
  const Custom = components?.[field.type];
  if (Custom) return <Custom field={field} value={value} onChange={onChange} disabled={disabled} id={id} />;
  if (field.type === 'repeat') {
    const items = Array.isArray(value) ? value as Record<string, unknown>[] : [];
    return <div className="qa-repeat">{items.map((item, index) => <fieldset className="qa-repeat-item" key={index}><legend>{t.item} {index + 1}</legend>{field.fields?.map(child => <div className="qa-child" key={child.id}><label id={`${id}-${index}-${child.id}-label`} htmlFor={`${id}-${index}-${child.id}`}>{child.prompt}{!child.required && ` (${t.optional})`}</label>{child.help && <p className="qa-help">{child.help}</p>}<FieldControl field={child} value={item[child.id]} onChange={v => { const next = items.slice(); const row = { ...item }; if (v === undefined) delete row[child.id]; else row[child.id] = v; next[index] = row; onChange(next); }} disabled={disabled} components={components} t={t} id={`${id}-${index}-${child.id}`} /></div>)}<button type="button" className="qa-secondary" disabled={disabled || items.length <= (field.min_items ?? 0)} onClick={() => onChange(items.filter((_, i) => i !== index))}>{t.remove} {index + 1}</button></fieldset>)}<button type="button" className="qa-secondary" disabled={disabled || items.length >= (field.max_items ?? 100)} onClick={() => onChange([...items, {}])}>{t.add}</button></div>;
  }
  if (field.type === 'rating' && Number(field.constraints?.max ?? 5) - Number(field.constraints?.min ?? 1) > 20) {
    return <input className="qa-input" id={id} type="number" step={1} min={field.constraints?.min ?? 1} max={field.constraints?.max ?? 5} value={value == null ? '' : String(value)} disabled={disabled} aria-required={field.required} onChange={event => onChange(event.target.value === '' ? undefined : Number(event.target.value))} />;
  }
  if (field.type === 'single' || field.type === 'multiple' || field.type === 'boolean' || field.type === 'rating') {
    const choices = field.type === 'boolean' ? [{ value: true, label: t.yes }, { value: false, label: t.no }] : field.type === 'rating' ? Array.from({ length: Number(field.constraints?.max ?? 5) - Number(field.constraints?.min ?? 1) + 1 }, (_, i) => ({ value: i + Number(field.constraints?.min ?? 1), label: String(i + Number(field.constraints?.min ?? 1)) })) : field.choices ?? [];
    return <div className="qa-options" role="group" aria-labelledby={`${id}-label`}>{choices.map((choice, index) => { const selected = field.type === 'multiple' ? Array.isArray(value) && value.includes(choice.value) : value === choice.value; return <label className="qa-option" key={String(choice.value)}><input id={index === 0 ? id : undefined} type={field.type === 'multiple' ? 'checkbox' : 'radio'} name={id} checked={selected} disabled={disabled} onChange={() => onChange(field.type === 'multiple' ? selected ? (value as unknown[]).filter(v => v !== choice.value) : [...(Array.isArray(value) ? value : []), choice.value] : choice.value)} /><span>{choice.label}{'help' in choice && choice.help && <small>{String(choice.help)}</small>}</span></label>; })}</div>;
  }
  if (field.type === 'calculated') return <output id={id} aria-live="polite">{value == null ? '—' : String(value)}</output>;
  if (!['text', 'integer', 'number', 'date'].includes(field.type)) return <p role="alert" className="qa-error">{t.unsupported}</p>;
  return <input className="qa-input" id={id} type={field.type === 'integer' || field.type === 'number' ? 'number' : field.type === 'date' ? 'date' : 'text'} step={field.type === 'integer' ? 1 : field.type === 'number' ? 'any' : undefined} min={field.constraints?.min as number | undefined} max={field.constraints?.max as number | undefined} minLength={field.constraints?.min_length as number | undefined} maxLength={field.constraints?.max_length as number | undefined} placeholder={field.placeholder ?? undefined} value={value == null ? '' : String(value)} disabled={disabled} aria-required={field.required} onChange={event => onChange(event.target.value === '' ? undefined : field.type === 'integer' || field.type === 'number' ? Number(event.target.value) : event.target.value)} />;
});

function Question({ field, stateValue, controller, components, t }: { field: PublicField; stateValue: unknown; controller: QuestionnaireController; components?: QuestionnaireProps['components']; t: Messages }) {
  const id = useId();
  let drafts = pendingDrafts.get(controller);
  if (!drafts) { drafts = new Map(); pendingDrafts.set(controller, drafts); }
  const pending = drafts;
  const [value, setValue] = useState<unknown>(() => pending.has(field.id) ? pending.get(field.id) : stateValue ?? field.default ?? (field.type === 'repeat' ? Array.from({ length: field.min_items ?? 0 }, () => ({})) : undefined));
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const errorRef = useRef<HTMLDivElement>(null);
  const errorTarget = useRef(id);
  useEffect(() => { if (error && !busy) (document.getElementById(errorTarget.current) ?? errorRef.current)?.focus(); }, [error, busy]);
  const supports = (item: PublicField): boolean => (['text', 'integer', 'number', 'date', 'single', 'multiple', 'boolean', 'rating', 'repeat', 'calculated'].includes(item.type) || !!components?.[item.type]) && (item.fields?.every(supports) ?? true);
  const supported = supports(field);
  const refresh = (controller as QuestionnaireController & { refresh?: () => Promise<unknown> }).refresh;
  async function act(operation: () => Promise<unknown>) { if (busy) return; setBusy(true); setError(''); try { await operation(); } catch (e) { const path = (e as { response?: { data?: { error?: { path?: string | null } } } })?.response?.data?.error?.path; errorTarget.current = path?.startsWith(`${field.id}[`) ? id + path.slice(field.id.length).replace(/\[(\d+)\]/g, '-$1').replace(/\./g, '-') : id; setError(errorMessage(e, t)); } finally { setBusy(false); } }
  function next(event: FormEvent) { event.preventDefault(); if (!supported) { setError(t.unsupported); return; } if (value === undefined || value === null || value === '') { setError(t.required); return; } void act(async () => { const result = await (stateValue === undefined ? controller.submit(field.id, value) : controller.revise(field.id, value)); pending.delete(field.id); return result; }); }
  return <form onSubmit={next} noValidate className="qa-question">{error && <div ref={errorRef} tabIndex={-1} role="alert" className="qa-error-summary"><strong>{t.invalid}</strong><p>{error}</p><a href={`#${id}`}>{field.prompt}</a>{error === t.conflict && refresh && <button type="button" className="qa-secondary" disabled={busy} onClick={() => void act(refresh)}>{t.retry}</button>}</div>}<div className="qa-field"><label id={`${id}-label`} htmlFor={id} className="qa-label">{field.prompt}{!field.required && <span className="qa-optional"> {t.optional}</span>}</label>{field.help && <p className="qa-help">{field.help}</p>}<FieldControl field={field} value={value} onChange={v => { pending.set(field.id, v); setValue(v); }} disabled={busy} components={components} t={t} id={id} /></div><div className="qa-actions"><button type="button" className="qa-secondary" disabled={busy} onClick={() => void act(() => controller.previous())}>{t.previous}</button>{!field.required && <button type="button" className="qa-secondary" disabled={busy} onClick={() => void act(async () => { const result = await controller.skip(field.id); pending.delete(field.id); return result; })}>{t.skip}</button>}<button type="submit" disabled={busy || !supported}>{t.next}</button></div></form>;
}

export function Questionnaire({ definition, controller, components, locale, theme }: QuestionnaireProps) {
  const state = useQuestionnaire(controller);
  const t = (locale || definition.default_locale).toLowerCase().startsWith('fr') ? messages.fr : messages.en;
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const current = state.current;
  const page = current && state.pages?.find(p => p.field_ids.includes(current.id));
  const fields = definition.fields;
  const terminal = state.status !== 'active';
  async function act(operation: () => Promise<unknown>) { if (busy) return; setBusy(true); setError(''); try { await operation(); } catch (e) { setError(errorMessage(e, t)); } finally { setBusy(false); } }
  return <section className="qa-questionnaire" style={theme} lang={locale || definition.default_locale}><header className="qa-header"><h2>{definition.title}</h2>{state.progress && !terminal && <p aria-live="polite">{state.progress.answered} / {state.progress.visible} {t.progress}</p>}</header>{terminal ? <div aria-live="polite"><h3>{state.status === 'expired' ? t.expired : t.complete}</h3>{state.result && <div><p>{t.score}: {state.result.earned} / {state.result.possible}{state.result.percentage != null && ` (${state.result.percentage.toFixed(1)}%)`}</p>{state.result.passed != null && <p>{state.result.passed ? t.passed : t.failed}</p>}{state.result.items?.map(item => { const field = fields.find(f => f.id === item.field_id); return <section className="qa-feedback" key={item.field_id}><h4>{field?.prompt ?? item.field_id}</h4><p>{item.earned} / {item.possible}</p><p>{t.correct}: {field ? displayValue(item.answers, field, t) : (item.answers ?? []).join(', ')}</p>{item.explanation && <p>{item.explanation}</p>}</section>; })}</div>}</div> : current ? <>{page && <h3 className="qa-page-title">{page.title}</h3>}<Question key={current.id} field={current} stateValue={state.answers[current.id]} controller={controller} components={components} t={t} /></> : <div><h3>{t.review}</h3><dl className="qa-review">{fields.filter(f => Object.prototype.hasOwnProperty.call(state.answers, f.id)).map(f => <div key={f.id}><dt>{f.prompt}</dt><dd>{displayValue(state.answers[f.id], f, t)}</dd></div>)}</dl>{error && <div role="alert" className="qa-error"><p>{error}</p>{error === t.conflict && controller.refresh && <button type="button" className="qa-secondary" disabled={busy} onClick={() => void act(() => controller.refresh!())}>{t.retry}</button>}</div>}<div className="qa-actions"><button type="button" className="qa-secondary" disabled={busy} onClick={() => void act(() => controller.previous())}>{t.edit}</button><button type="button" disabled={busy} onClick={() => void act(() => controller.finalize())}>{t.submit}</button></div></div>}{Object.keys(state.computed ?? {}).length > 0 && !terminal && <dl className="qa-computed" aria-live="polite">{fields.filter(f => f.type === 'calculated' && Object.prototype.hasOwnProperty.call(state.computed, f.id)).map(f => <div key={f.id}><dt>{f.prompt}</dt><dd><output>{String(state.computed[f.id] ?? '—')}</output></dd></div>)}</dl>}</section>;
}
