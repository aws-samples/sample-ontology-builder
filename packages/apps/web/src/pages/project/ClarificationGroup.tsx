import { ArrowLeft, ArrowRight, Check, HelpCircle, PenLine } from 'lucide-react';
import { useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { panelId, TabList, tabId } from '../../components/Tabs';
import type { ClarificationBatchItem, ClarifyReply, Question } from '../../lib/questions';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { questionLabels } from './question-labels';
import {
  clarificationOffer,
  clarificationReply,
  emptyClarificationDraft,
  isPendingClarification,
  type ClarificationDraft,
  type ClarificationOffer,
} from './clarification-batch';
import './scope-selection.css';
import './clarification-group.css';

type GroupState = {
  offers: string;
  drafts: Record<string, ClarificationDraft>;
  active: string;
  reviewed: string;
  wasBusy: boolean;
  sawOwnBusy: boolean;
  wasFailed: boolean;
  retry: boolean;
};

/** Independent answers, reviewed once. No tool call or learning occurs while choosing. */
export function ClarificationGroup({
  questions,
  snapshot,
  canReply,
  busy,
  failed = false,
  onReply,
  onReplyBatch,
}: {
  questions: Question[];
  snapshot?: KnowledgeSnapshot;
  canReply: boolean;
  busy: boolean;
  failed?: boolean;
  onReply: (id: string, reply: ClarifyReply) => void;
  onReplyBatch: (items: ClarificationBatchItem[]) => void;
}) {
  const { t } = useTranslation('project');
  const label = (text: string, context = text) => questionLabels(text, snapshot, context);
  const id = useId();
  const offers = questions
    .map(clarificationOffer)
    .filter((offer): offer is ClarificationOffer => Boolean(offer));
  const offerKey = offers.map((offer) => offer.signature).join('\n');
  const [state, setState] = useState<GroupState>(() => ({
    offers: offerKey,
    drafts: Object.fromEntries(
      offers.map((offer) => [offer.question.id, emptyClarificationDraft(offer)]),
    ),
    active: offers[0]?.question.id ?? 'review',
    reviewed: '',
    wasBusy: busy,
    sawOwnBusy: false,
    wasFailed: failed,
    retry: false,
  }));
  const submitted = useRef('');
  let current = state;
  // Preserve each untouched draft; changed offers require a fresh choice and review.
  if (state.offers !== offerKey || state.wasBusy !== busy || state.wasFailed !== failed) {
    const drafts = Object.fromEntries(
      offers.map((offer) => {
        const previous = state.drafts[offer.question.id];
        return [
          offer.question.id,
          previous?.signature === offer.signature ? previous : emptyClarificationDraft(offer),
        ];
      }),
    );
    const hadSent = Object.values(drafts).some((draft) => draft.sent);
    const retry = (failed && !state.wasFailed) || (state.sawOwnBusy && !busy);
    const remaining = offers.filter(
      (offer) => isPendingClarification(offer.question) && drafts[offer.question.id].sent,
    );
    if (retry)
      for (const offer of remaining)
        drafts[offer.question.id] = { ...drafts[offer.question.id], sent: false };
    const changed = state.offers !== offerKey;
    const newOffer = offers.find(
      (offer) => state.drafts[offer.question.id]?.signature !== offer.signature,
    );
    current = {
      ...state,
      offers: offerKey,
      drafts,
      wasBusy: busy,
      wasFailed: failed,
      sawOwnBusy: retry ? false : state.sawOwnBusy || (hadSent && busy),
      retry: state.retry || (retry && remaining.length > 0),
      reviewed: changed || retry ? '' : state.reviewed,
      active: changed
        ? (newOffer?.question.id ??
          (offers.some((offer) => offer.question.id === state.active)
            ? state.active
            : (offers[0]?.question.id ?? 'review')))
        : state.active,
    };
    setState(current);
  }
  const candidates = offers.filter(
    (offer) => isPendingClarification(offer.question) && !current.drafts[offer.question.id].sent,
  );
  const batch = candidates.flatMap((offer) => {
    const reply = clarificationReply(offer, current.drafts[offer.question.id]);
    return reply ? [{ ...offer.snapshot, reply }] : [];
  });
  const reviewKey = JSON.stringify(batch);
  const ready = candidates.length > 0 && batch.length === candidates.length && batch.length <= 16;
  const locked = busy || !canReply;
  const allSubmitted = offers.length > 0 && candidates.length === 0;
  const allConfirmed = offers.every((offer) => offer.question.status === 'clarified');
  const tabs = [...offers.map((offer) => offer.question.id), 'review'];
  const active = tabs.includes(current.active) ? current.active : tabs[0];
  const at = tabs.indexOf(active);
  const offer = offers.find((item) => item.question.id === active);
  const draft = offer ? current.drafts[offer.question.id] : undefined;
  useEffect(() => {
    if (!allSubmitted) submitted.current = '';
  }, [allSubmitted, current.retry]);
  useEffect(() => {
    const button = document.getElementById(tabId(id, active));
    const list = button?.parentElement;
    if (!button || !list || allSubmitted) return;
    // Keep the selected tab visible without moving the surrounding conversation.
    const reveal = () => {
      const target = button.getBoundingClientRect();
      const bounds = list.getBoundingClientRect();
      if (target.left < bounds.left) list.scrollLeft -= bounds.left - target.left;
      else if (target.right > bounds.right) list.scrollLeft += target.right - bounds.right;
    };
    reveal();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(reveal);
    observer.observe(list);
    return () => observer.disconnect();
  }, [active, allSubmitted, id]);
  const move = (next: string) => {
    setState((previous) => ({
      ...previous,
      active: next,
      reviewed: next === 'review' ? reviewKey : '',
    }));
  };
  const update = (change: Partial<ClarificationDraft>) => {
    if (!offer || locked || offer.question.status === 'clarified' || draft?.sent) return;
    setState((previous) => ({
      ...previous,
      reviewed: '',
      drafts: {
        ...previous.drafts,
        [offer.question.id]: { ...previous.drafts[offer.question.id], ...change },
      },
    }));
  };
  const submit = () => {
    if (
      locked ||
      active !== 'review' ||
      current.reviewed !== reviewKey ||
      !ready ||
      submitted.current === reviewKey
    )
      return;
    submitted.current = reviewKey;
    setState((previous) => ({
      ...previous,
      retry: false,
      sawOwnBusy: false,
      drafts: {
        ...previous.drafts,
        ...Object.fromEntries(
          candidates.map((item) => [
            item.question.id,
            { ...previous.drafts[item.question.id], sent: true },
          ]),
        ),
      },
    }));
    if (batch.length === 1) onReply(batch[0].question_id, batch[0].reply);
    else onReplyBatch(batch);
  };
  const status = (item: ClarificationOffer) =>
    item.question.status === 'clarified'
      ? t('clarificationGroup.confirmed')
      : current.drafts[item.question.id].sent
        ? t('clarificationGroup.sending')
        : clarificationReply(item, current.drafts[item.question.id])
          ? t('clarificationGroup.ready')
          : t('clarificationGroup.choose');
  if (!offers.length) return null;
  return (
    <section
      className="scope-selection clarification-group"
      aria-label={t('clarificationGroup.title')}
      aria-busy={busy || undefined}
    >
      <header className="scope-selection-heading">
        <div>
          <HelpCircle size={18} aria-hidden="true" />
          <h3>{t('clarificationGroup.title')}</h3>
        </div>
        <output aria-live="polite">
          {allSubmitted
            ? t(allConfirmed ? 'clarificationGroup.submitted' : 'clarificationGroup.sending')
            : t('clarificationGroup.count', { ready: batch.length, total: candidates.length })}
        </output>
      </header>
      {allSubmitted ? (
        <div className="clarification-group-submitted" role="status">
          <p>
            <Check size={15} aria-hidden="true" />
            {allConfirmed ? t('clarificationGroup.confirmedAll') : t('clarificationGroup.sending')}
          </p>
          <ul>
            {offers.map((item) => (
              <li key={item.question.id}>
                <span>{label(item.question.question)}</span>
                <small>{status(item)}</small>
              </li>
            ))}
          </ul>
        </div>
      ) : (
        <>
          <p className="scope-selection-description">{t('clarificationGroup.description')}</p>
          <TabList
            label={t('clarificationGroup.tabs')}
            tabs={tabs}
            value={active}
            onChange={move}
            idBase={id}
            className="scope-selection-tabs clarification-group-tabs"
            render={(key) => {
              const item = offers.find((candidate) => candidate.question.id === key);
              return item ? (
                <>
                  <span className="clarification-group-tab-number" aria-hidden="true">
                    {offers.indexOf(item) + 1}
                  </span>
                  <span title={label(item.question.question)}>{label(item.question.question)}</span>
                  {clarificationReply(item, current.drafts[item.question.id]) && (
                    <Check size={13} aria-hidden="true" />
                  )}
                </>
              ) : (
                <span>{t('scopeSelection.review')}</span>
              );
            }}
          />
          <div
            key={active}
            className="scope-selection-panel clarification-group-panel"
            id={panelId(id, active)}
            role="tabpanel"
            aria-labelledby={tabId(id, active)}
            tabIndex={0}
          >
            {active === 'review' ? (
              <>
                <h4>{t('clarificationGroup.reviewTitle')}</h4>
                <ul className="clarification-group-review">
                  {offers.map((item) => {
                    const itemDraft = current.drafts[item.question.id];
                    const reply = clarificationReply(item, itemDraft);
                    const scope = item.snapshot.scope_selection;
                    return (
                      <li key={item.question.id}>
                        <button type="button" onClick={() => move(item.question.id)}>
                          <strong>{label(item.question.question)}</strong>
                          <small>{status(item)}</small>
                        </button>
                        {item.question.status !== 'clarified' &&
                          reply &&
                          (scope ? (
                            <ul>
                              {scope.parts
                                .filter((part) => itemDraft.selected.includes(part.index))
                                .map((part) => (
                                  <li key={part.index}>
                                    {label(part.question, item.question.question)}
                                  </li>
                                ))}
                            </ul>
                          ) : (
                            <p>
                              {reply.text ??
                                item.snapshot.clarification?.options[reply.option!]?.label}
                              {reply.remember && (
                                <small> · {t('clarificationGroup.remembered')}</small>
                              )}
                            </p>
                          ))}
                      </li>
                    );
                  })}
                </ul>
              </>
            ) : offer && draft ? (
              <>
                <h4>{label(offer.question.question)}</h4>
                {offer.question.status === 'clarified' || draft.sent ? (
                  <p className="clarification-group-status">
                    <Check size={15} aria-hidden="true" />
                    {status(offer)}
                  </p>
                ) : (
                  <fieldset className="scope-selection-controls" disabled={locked}>
                    <legend className="visually-hidden">{label(offer.question.question)}</legend>
                    {offer.snapshot.scope_selection ? (
                      <>
                        <p className="clarification-group-prompt">
                          {t('clarificationGroup.scopePrompt', {
                            max: offer.snapshot.scope_selection.max_selected,
                          })}
                        </p>
                        <div className="clarification-group-options">
                          {offer.snapshot.scope_selection.parts.map((part) => (
                            <label className="clarification-group-option" key={part.index}>
                              <input
                                type="checkbox"
                                checked={draft.selected.includes(part.index)}
                                disabled={
                                  !draft.selected.includes(part.index) &&
                                  draft.selected.length >=
                                    offer.snapshot.scope_selection!.max_selected
                                }
                                onChange={(event) =>
                                  update({
                                    selected: event.target.checked
                                      ? [...draft.selected, part.index]
                                      : draft.selected.filter((index) => index !== part.index),
                                  })
                                }
                              />
                              <span>{label(part.question, offer.question.question)}</span>
                            </label>
                          ))}
                        </div>
                      </>
                    ) : (
                      <>
                        <p className="clarification-group-prompt">
                          {label(
                            offer.snapshot.clarification?.question ?? '',
                            offer.question.question,
                          )}
                        </p>
                        <div
                          className="clarification-group-options"
                          role="radiogroup"
                          aria-label={label(
                            offer.snapshot.clarification?.question ?? '',
                            offer.question.question,
                          )}
                        >
                          {offer.snapshot.clarification?.options.map((option, index) => (
                            <label className="clarification-group-option" key={index}>
                              <input
                                type="radio"
                                name={`${id}-${offer.question.id}`}
                                checked={draft.choice === index}
                                onChange={() => update({ choice: index })}
                              />
                              <span>
                                <strong>{option.label}</strong>
                                {option.description && <small>{option.description}</small>}
                                {option.refers.some((ref) => ref.values?.length) && (
                                  <small>
                                    {option.refers.flatMap((ref) => ref.values ?? []).join(', ')}
                                  </small>
                                )}
                              </span>
                            </label>
                          ))}
                          <label className="clarification-group-option">
                            <input
                              type="radio"
                              name={`${id}-${offer.question.id}`}
                              checked={draft.choice === 'text'}
                              onChange={() => update({ choice: 'text' })}
                            />
                            <span>
                              <strong>
                                <PenLine size={13} aria-hidden="true" /> {t('clarify.ownWords')}
                              </strong>
                            </span>
                          </label>
                        </div>
                        {draft.choice === 'text' && (
                          <textarea
                            className="clarify-text"
                            rows={3}
                            aria-label={t('clarify.meaningOf', {
                              term: offer.snapshot.clarification?.term ?? '',
                            })}
                            value={draft.text}
                            onChange={(event) => update({ text: event.target.value })}
                          />
                        )}
                        {offer.snapshot.clarification?.kind !== 'choice' ? (
                          <label className="clarify-remember clarification-group-remember">
                            <input
                              type="checkbox"
                              checked={draft.remember}
                              onChange={(event) => update({ remember: event.target.checked })}
                            />
                            <span>
                              <strong>
                                {t('clarify.remember', {
                                  term: offer.snapshot.clarification?.term ?? '',
                                })}
                              </strong>
                              <small>{t('clarify.rememberHint')}</small>
                            </span>
                          </label>
                        ) : (
                          <p className="clarification-group-note">{t('clarify.forThisQuestion')}</p>
                        )}
                      </>
                    )}
                  </fieldset>
                )}
              </>
            ) : null}
          </div>
          <footer className="scope-selection-footer">
            <span className="clarification-group-note">
              {!ready && t('clarificationGroup.completeAll')}
            </span>
            <div className="scope-selection-navigation">
              <Button variant="secondary" disabled={at === 0} onClick={() => move(tabs[at - 1])}>
                <ArrowLeft size={14} aria-hidden="true" />
                {t('scopeSelection.previous')}
              </Button>
              {active === 'review' ? (
                <Button
                  disabled={locked || !ready || current.reviewed !== reviewKey}
                  onClick={submit}
                >
                  {t('clarificationGroup.submit')}
                </Button>
              ) : (
                <Button onClick={() => move(tabs[at + 1])}>
                  {at === tabs.length - 2 ? t('scopeSelection.review') : t('scopeSelection.next')}
                  <ArrowRight size={14} aria-hidden="true" />
                </Button>
              )}
            </div>
          </footer>
          {(failed || current.retry) && (
            <p className="scope-selection-feedback" role="alert">
              {t('clarificationGroup.retry')}
            </p>
          )}
        </>
      )}
    </section>
  );
}
