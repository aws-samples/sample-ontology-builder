import { ArrowLeft, ArrowRight, Check, HelpCircle } from 'lucide-react';
import { useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { panelId, TabList, tabId } from '../../components/Tabs';
import type { ClarificationBatchItem, ClarifyReply, Question } from '../../lib/questions';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { ClarificationItem } from './ClarificationItem';
import { questionLabels } from './question-labels';
import { ChoiceLocation } from './ChoiceLocation';
import { HistoryRecord } from './ConversationActivity';
import {
  clarificationOffer,
  clarificationReply,
  isPendingClarification,
  type ClarificationDraft,
  type ClarificationOffer,
} from './clarification-batch';
import { useChoiceLayout } from './useChoiceLayout';
import { useChoiceDrafts } from './ChoiceDrafts';
import './scope-selection.css';
import './clarification-group.css';

type GroupState = {
  offers: string;
  drafts: Record<string, ClarificationDraft>;
  active: string;
  interacted: boolean;
  reviewed: string;
  wasBusy: boolean;
  sawOwnBusy: boolean;
  wasFailed: boolean;
  retry: boolean;
};

/** Two questions about the same value, in the same words with the same choices. */
const asksTheSame = (one: ClarificationOffer, other: ClarificationOffer) =>
  one.question.id !== other.question.id &&
  one.question.conversation_id === other.question.conversation_id &&
  one.snapshot.knowledge_version === other.snapshot.knowledge_version &&
  !one.snapshot.scope_selection &&
  !other.snapshot.scope_selection &&
  one.snapshot.clarification?.kind === 'choice' &&
  JSON.stringify(one.snapshot.clarification) === JSON.stringify(other.snapshot.clarification);

/** Independent answers, reviewed once. No tool call or learning occurs while choosing. */
export function ClarificationGroup({
  questions,
  snapshot,
  choiceHost,
  historyId,
  historyLabel,
  canReply,
  busy,
  failed = false,
  onReply,
  onReplyBatch,
}: {
  questions: Question[];
  snapshot?: KnowledgeSnapshot;
  choiceHost?: HTMLElement | null;
  historyId?: string;
  historyLabel?: string;
  canReply: boolean;
  busy: boolean;
  failed?: boolean;
  onReply: (id: string, reply: ClarifyReply) => void;
  onReplyBatch: (items: ClarificationBatchItem[]) => void;
}) {
  const { t } = useTranslation('project');
  const retained = useChoiceDrafts();
  const label = (text: string, context = text) => questionLabels(text, snapshot, context);
  const id = useId();
  const offers = questions
    .map(clarificationOffer)
    .filter((offer): offer is ClarificationOffer => Boolean(offer));
  const offerKey = offers.map((offer) => offer.signature).join('\n');
  const [state, setState] = useState<GroupState>(() => ({
    offers: offerKey,
    drafts: Object.fromEntries(offers.map((offer) => [offer.question.id, retained.read(offer)])),
    active: offers[0]?.question.id ?? 'review',
    interacted: false,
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
          previous?.signature === offer.signature ? previous : retained.read(offer),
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
      // Until the reader starts, asynchronous arrival order must not leave a later tab selected.
      active: changed
        ? !state.interacted
          ? (offers[0]?.question.id ?? 'review')
          : offers.some((offer) => offer.question.id === state.active)
            ? state.active
            : (newOffer?.question.id ?? offers[0]?.question.id ?? 'review')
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
  const scopeOnly = offers.every((offer) => offer.snapshot.scope_selection);
  const title = t(
    allSubmitted
      ? 'clarificationGroup.submitted'
      : scopeOnly
        ? 'scopeSelection.title'
        : 'clarificationGroup.title',
  );
  const tabs = [...offers.map((offer) => offer.question.id), 'review'];
  const active = tabs.includes(current.active) ? current.active : tabs[0];
  // As tall from the start as the longest of its questions, never past the conversation's
  // height, so the footer stays where it is from one to the next (useChoiceLayout).
  const { attach: choiceLayout, sizing } = useChoiceLayout(active, !allSubmitted, {
    items: offerKey,
    reviewing: active === 'review',
  });
  const at = tabs.indexOf(active);
  const offer = offers.find((item) => item.question.id === active);
  const draft = offer ? current.drafts[offer.question.id] : undefined;
  // Reuse a choice only after an explicit action, for identical questions about
  // the same value. Existing drafts and different meanings remain independent.
  const sameChoiceOffers =
    offer && draft && typeof draft.choice === 'number'
      ? candidates.filter((item) => {
          const target = current.drafts[item.question.id];
          return asksTheSame(offer, item) && target.choice === null && target.text === '';
        })
      : [];
  const applySameChoice = () => {
    if (locked || !draft || draft.sent || typeof draft.choice !== 'number') return;
    const changed = Object.fromEntries(
      sameChoiceOffers.map((item) => {
        const next = { ...current.drafts[item.question.id], choice: draft.choice, remember: false };
        retained.write(item, next);
        return [item.question.id, next];
      }),
    );
    setState((previous) => ({
      ...previous,
      interacted: true,
      reviewed: '',
      drafts: { ...previous.drafts, ...changed },
    }));
  };
  useEffect(() => {
    if (!allSubmitted) submitted.current = '';
  }, [allSubmitted, current.retry]);
  const move = (next: string) => {
    setState((previous) => ({
      ...previous,
      active: next,
      interacted: true,
      reviewed: next === 'review' ? reviewKey : '',
    }));
  };
  const update = (change: Partial<ClarificationDraft>) => {
    if (!offer || locked || offer.question.status === 'clarified' || draft?.sent) return;
    retained.write(offer, { ...current.drafts[offer.question.id], ...change });
    setState((previous) => ({
      ...previous,
      interacted: true,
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
  const sharedChoice = (items: ClarificationOffer[]) =>
    items.length > 0 && (
      <div className="clarification-group-shared">
        <button type="button" onClick={applySameChoice}>
          {t('clarificationGroup.applySame', { count: items.length })}
        </button>
        <span>
          {items
            .map((item) => t('clarificationGroup.item', { number: offers.indexOf(item) + 1 }))
            .join(' · ')}
        </span>
      </div>
    );
  if (!offers.length) return null;
  const content = (
    <section
      ref={choiceLayout}
      className="scope-selection clarification-group"
      aria-label={title}
      aria-busy={busy || undefined}
    >
      <header className="scope-selection-heading">
        <div>
          <HelpCircle size={18} aria-hidden="true" />
          <h3>{title}</h3>
        </div>
        <output aria-live="polite">
          {allSubmitted
            ? t(allConfirmed ? 'clarificationGroup.submitted' : 'clarificationGroup.sending')
            : t(scopeOnly ? 'clarificationGroup.scopeCount' : 'clarificationGroup.count', {
                ready: batch.length,
                total: candidates.length,
              })}
        </output>
        {!allSubmitted && (
          <p className="clarification-group-guidance" role="status">
            {t(
              locked
                ? 'clarificationGroup.busy'
                : scopeOnly
                  ? 'scopeSelection.groupDescription'
                  : 'clarificationGroup.description',
            )}
          </p>
        )}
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
          <TabList
            label={t('clarificationGroup.tabs')}
            tabs={tabs}
            value={active}
            onChange={move}
            idBase={id}
            className="scope-selection-tabs clarification-group-tabs"
            render={(key) => {
              const item = offers.find((candidate) => candidate.question.id === key);
              if (!item) return <span>{t('scopeSelection.review')}</span>;
              const complete =
                item.question.status === 'clarified' ||
                Boolean(clarificationReply(item, current.drafts[item.question.id]));
              const subject = label(item.question.question);
              return (
                <span
                  className="clarification-group-tab-content"
                  title={subject}
                  data-question-id={item.question.id}
                >
                  <span className="clarification-group-tab-label" aria-hidden="true">
                    {t('clarificationGroup.item', { number: offers.indexOf(item) + 1 })}
                  </span>
                  <span className="visually-hidden">{subject}</span>
                  <span
                    className="clarification-group-tab-check"
                    data-complete={complete || undefined}
                    aria-hidden="true"
                  >
                    {complete && <Check size={13} />}
                  </span>
                </span>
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
              <ClarificationItem
                offer={offer}
                draft={draft}
                name={`${id}-${offer.question.id}`}
                label={label}
                locked={locked}
                settled={
                  offer.question.status === 'clarified' || draft.sent ? status(offer) : undefined
                }
                shared={sharedChoice(sameChoiceOffers)}
                onChange={update}
              />
            ) : null}
          </div>
          {sizing && (
            // Each question drawn once, unseen, for how tall it is.
            <div className="clarification-group-sizes" aria-hidden="true" inert>
              {offers.map((item) => (
                <div
                  key={item.question.id}
                  className="scope-selection-panel clarification-group-panel"
                  data-choice-size
                >
                  <ClarificationItem
                    offer={item}
                    draft={current.drafts[item.question.id]}
                    name={`${id}-${item.question.id}-size`}
                    label={label}
                    locked
                    // Room for the offer to share a choice, which comes once one is made.
                    shared={sharedChoice(candidates.filter((other) => asksTheSame(item, other)))}
                    onChange={update}
                  />
                </div>
              ))}
            </div>
          )}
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
                  {t(scopeOnly ? 'scopeSelection.submit' : 'clarificationGroup.submit')}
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
  // Keep the drafts mounted while their presentation moves between current choices and history.
  return (
    <HistoryRecord
      kind="selection"
      id={historyId ?? `group-${id}`}
      label={historyLabel}
      active={allSubmitted}
    >
      <ChoiceLocation active={!allSubmitted} host={choiceHost}>
        {content}
      </ChoiceLocation>
    </HistoryRecord>
  );
}
