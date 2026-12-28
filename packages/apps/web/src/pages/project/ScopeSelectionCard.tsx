import { ArrowDown, ArrowLeft, ArrowRight, Check, HelpCircle, Minus } from 'lucide-react';
import { useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { panelId, TabList, tabId } from '../../components/Tabs';
import type { ClarifyReply, Question, ScopeSelection } from '../../lib/questions';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { questionLabels } from './question-labels';
import { useChoiceLayout } from './useChoiceLayout';
import { useChoiceSubmission } from './useChoiceSubmission';
import { useChoiceDrafts } from './ChoiceDrafts';
import { clarificationOffer } from './clarification-batch';
import './scope-selection.css';

/** Unknown/old metadata stays on the existing single-clarification path. */
export function readScopeSelection(value: unknown): ScopeSelection | undefined {
  if (!value || typeof value !== 'object') return undefined;
  const candidate = value as Partial<ScopeSelection>;
  if (
    typeof candidate.id !== 'string' ||
    !candidate.id.trim() ||
    !Number.isSafeInteger(candidate.max_selected) ||
    (candidate.max_selected ?? 0) < 1 ||
    !Array.isArray(candidate.parts) ||
    !candidate.parts.length
  )
    return undefined;
  const indexes = new Set<number>();
  for (const part of candidate.parts) {
    if (
      !part ||
      !Number.isSafeInteger(part.index) ||
      part.index < 0 ||
      indexes.has(part.index) ||
      typeof part.question !== 'string' ||
      !part.question.trim()
    )
      return undefined;
    indexes.add(part.index);
  }
  return candidate as ScopeSelection;
}

/** Choose saved subquestions locally, then submit one scoped continuation. */
export function ScopeSelectionCard({
  question,
  selection,
  snapshot,
  canReply,
  busy,
  failed = false,
  onReply,
}: {
  question: Question;
  selection: ScopeSelection;
  snapshot?: KnowledgeSnapshot;
  canReply: boolean;
  busy: boolean;
  failed?: boolean;
  onReply: (reply: ClarifyReply) => void;
}) {
  const { t } = useTranslation('project');
  const retained = useChoiceDrafts();
  const offer = clarificationOffer(question);
  const seed = offer && retained.read(offer);
  const id = useId();
  const tabs = [...selection.parts.map((part) => `part-${part.index}`), 'review'];
  const [active, setActive] = useState(
    question.status === 'clarified' || !canReply ? 'review' : tabs[0],
  );
  const [selected, setSelected] = useState<Set<number>>(
    () =>
      new Set(
        seed?.selected ??
          (selection.parts.length <= selection.max_selected
            ? selection.parts.map((part) => part.index)
            : []),
      ),
  );
  const { sent, retry, begin } = useChoiceSubmission(question.status, busy, failed);
  const includeButton = useRef<HTMLButtonElement>(null);
  const skipButton = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const current = tabs.includes(active) ? active : 'review';
  const at = tabs.indexOf(current);
  const part = selection.parts.find((item) => `part-${item.index}` === current);
  const picked = selection.parts.filter((item) => selected.has(item.index));
  const reviewing = current === 'review';
  const answered = question.status === 'clarified' || sent;
  const { attach: choiceLayout } = useChoiceLayout(current, !answered, {
    preferredHeight: 380,
  });
  const locked = busy || !canReply || answered;
  const ready = picked.length > 0 && picked.length <= selection.max_selected;
  const allAllowed = selection.parts.length <= selection.max_selected;
  const included = Boolean(part && selected.has(part.index));
  const cannotInclude = !included && picked.length >= selection.max_selected;
  const move = (next: string) => {
    if (!locked) setActive(next);
  };
  const select = (next: Set<number>) => {
    setSelected(next);
    if (offer) retained.write(offer, { ...retained.read(offer), selected: [...next] });
  };
  const choose = (include: boolean) => {
    if (!part || locked || (include && cannotInclude)) return;
    const next = new Set(selected);
    if (include) next.add(part.index);
    else next.delete(part.index);
    select(next);
  };
  const submit = () => {
    if (!reviewing || !ready || locked || !begin()) return;
    onReply({ scope_selection_id: selection.id, selected_parts: picked.map((item) => item.index) });
  };
  if (question.status === 'clarified') {
    return (
      <section
        className="scope-selection scope-selection-complete"
        aria-label={t('scopeSelection.title')}
      >
        <p className="scope-selection-feedback" role="status">
          <Check size={14} aria-hidden="true" />
          {t('scopeSelection.submitted')}
        </p>
      </section>
    );
  }
  return (
    <section
      ref={choiceLayout}
      className="scope-selection"
      data-question-id={question.id}
      aria-label={t('scopeSelection.title')}
      aria-busy={busy || undefined}
    >
      <header className="scope-selection-heading">
        <div>
          <HelpCircle size={18} aria-hidden="true" />
          <h3>{t('scopeSelection.title')}</h3>
        </div>
        <output aria-live="polite">
          {t('scopeSelection.count', { selected: picked.length, total: selection.parts.length })}
        </output>
      </header>
      <p className="scope-selection-description">
        {allAllowed
          ? t('scopeSelection.description', { count: selection.parts.length })
          : t('scopeSelection.limited', {
              count: selection.parts.length,
              max: selection.max_selected,
            })}
      </p>
      <fieldset className="scope-selection-controls" disabled={locked}>
        <legend className="visually-hidden">{t('scopeSelection.title')}</legend>
        <TabList
          label={t('scopeSelection.tabs')}
          tabs={tabs}
          value={current}
          onChange={move}
          idBase={id}
          className="scope-selection-tabs"
          render={(key) => {
            if (key === 'review') return <span>{t('scopeSelection.review')}</span>;
            const index = tabs.indexOf(key);
            const item = selection.parts[index];
            return (
              <>
                {selected.has(item.index) ? (
                  <Check size={13} aria-hidden="true" />
                ) : (
                  <Minus size={13} aria-hidden="true" />
                )}
                <span title={questionLabels(item.question, snapshot)}>
                  {t('scopeSelection.questionTab', { number: index + 1 })}
                </span>
              </>
            );
          }}
        />
        <div
          key={current}
          ref={panel}
          className="scope-selection-panel"
          id={panelId(id, current)}
          role="tabpanel"
          aria-labelledby={tabId(id, current)}
          tabIndex={0}
        >
          {reviewing ? (
            <>
              <h4>{t('scopeSelection.reviewTitle')}</h4>
              <ul className="scope-selection-summary">
                {selection.parts.map((item, index) => (
                  <li key={item.index} data-included={selected.has(item.index) || undefined}>
                    <button type="button" onClick={() => move(`part-${item.index}`)}>
                      <span>
                        {index + 1}. {questionLabels(item.question, snapshot)}{' '}
                        <small>
                          (
                          {selected.has(item.index)
                            ? t('scopeSelection.included')
                            : t('scopeSelection.skipped')}
                          )
                        </small>
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            </>
          ) : (
            part && (
              <>
                <p className="scope-selection-position">
                  {t('scopeSelection.questionTab', { number: at + 1 })}
                </p>
                <h4 className="scope-selection-question">
                  {questionLabels(part.question, snapshot)}
                </h4>
                <div
                  className="scope-selection-options"
                  role="radiogroup"
                  aria-label={t('scopeSelection.choice')}
                  onKeyDown={(event) => {
                    if (
                      !['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(event.key) ||
                      locked
                    )
                      return;
                    event.preventDefault();
                    const include = event.key === 'ArrowLeft' || event.key === 'ArrowUp';
                    if (include && cannotInclude) return;
                    choose(include);
                    (include ? includeButton : skipButton).current?.focus();
                  }}
                >
                  <button
                    ref={includeButton}
                    type="button"
                    role="radio"
                    aria-checked={included}
                    tabIndex={included ? 0 : -1}
                    disabled={cannotInclude || locked}
                    onClick={() => choose(true)}
                  >
                    <Check size={16} aria-hidden="true" />
                    <span>
                      <strong>{t('scopeSelection.include')}</strong>
                      <small>{t('scopeSelection.includeHint')}</small>
                    </span>
                  </button>
                  <button
                    ref={skipButton}
                    type="button"
                    role="radio"
                    aria-checked={!included}
                    tabIndex={included ? -1 : 0}
                    onClick={() => choose(false)}
                  >
                    <Minus size={16} aria-hidden="true" />
                    <span>
                      <strong>{t('scopeSelection.skip')}</strong>
                      <small>{t('scopeSelection.skipHint')}</small>
                    </span>
                  </button>
                </div>
                {cannotInclude && (
                  <p className="scope-selection-limit">
                    {t('scopeSelection.atLimit', { max: selection.max_selected })}
                  </p>
                )}
              </>
            )
          )}
        </div>
        <footer className="scope-selection-footer">
          {reviewing && (
            <button
              type="button"
              className="scope-selection-scroll"
              aria-controls={panelId(id, current)}
              onClick={() => {
                const body = panel.current;
                if (body) {
                  body.scrollTo({
                    top: body.hasAttribute('data-choice-below')
                      ? body.scrollTop + body.clientHeight
                      : 0,
                  });
                }
              }}
            >
              <ArrowDown aria-hidden="true" size={16} />
              <span className="visually-hidden scope-selection-scroll-more">
                {t('scopeSelection.scrollMore')}
              </span>
              <span className="visually-hidden scope-selection-scroll-top">
                {t('scopeSelection.scrollTop')}
              </span>
            </button>
          )}
          <div className="scope-selection-shortcuts">
            {allAllowed && (
              <button
                type="button"
                onClick={() => select(new Set(selection.parts.map((item) => item.index)))}
                disabled={picked.length === selection.parts.length}
              >
                {t('scopeSelection.includeAll')}
              </button>
            )}
            {!picked.length && <span>{t('scopeSelection.chooseOne')}</span>}
          </div>
          <div className="scope-selection-navigation">
            <Button
              variant="secondary"
              disabled={at === 0 || locked}
              onClick={() => move(tabs[at - 1])}
            >
              <ArrowLeft size={14} aria-hidden="true" />
              {t('scopeSelection.previous')}
            </Button>
            {reviewing ? (
              <Button disabled={!ready || locked} onClick={submit}>
                {sent ? t('scopeSelection.submitting') : t('scopeSelection.submit')}
              </Button>
            ) : (
              <Button onClick={() => move(tabs[at + 1])}>
                {at === tabs.length - 2 ? t('scopeSelection.review') : t('scopeSelection.next')}
                <ArrowRight size={14} aria-hidden="true" />
              </Button>
            )}
          </div>
        </footer>
      </fieldset>
      {(failed || retry) && !sent && (
        <p className="scope-selection-feedback" role="alert">
          {t('scopeSelection.failed')}
        </p>
      )}
      {sent && (
        <p className="scope-selection-feedback" role="status">
          <Check size={14} aria-hidden="true" />
          {t('scopeSelection.submitting')}
        </p>
      )}
    </section>
  );
}
