import { Check, PenLine } from 'lucide-react';
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { askedLead } from '../../lib/asked-points';
import { AskedWords } from './AskedWords';
import { OwnWordsField } from './OwnWordsField';
import {
  clarificationAbout,
  ownWordsHint,
  type ClarificationDraft,
  type ClarificationOffer,
} from './clarification-batch';

/** One question of a group: what it asks, what it offers, and an answer in one's own words. */
export function ClarificationItem({
  offer,
  draft,
  name,
  label,
  locked,
  settled,
  shared,
  onChange,
}: {
  offer: ClarificationOffer;
  draft: ClarificationDraft;
  /** Its choices' own, apart from every other question's. */
  name: string;
  /** The words of a question with its tables called by their names. */
  label: (text: string, context?: string) => string;
  locked: boolean;
  /** Answered already: what is said in place of its choices. */
  settled?: string;
  /** Offers the choice made here to the other questions that ask the same. */
  shared?: ReactNode;
  onChange: (change: Partial<ClarificationDraft>) => void;
}) {
  const { t } = useTranslation('project');
  const { question } = offer.question;
  const asked = offer.snapshot.clarification;
  const scope = offer.snapshot.scope_selection;
  if (!asked) return null;
  const about = clarificationAbout(asked);
  const words = label(asked.question, question);
  return (
    <>
      <h4>{label(question)}</h4>
      {settled ? (
        <p className="clarification-group-status">
          <Check size={15} aria-hidden="true" />
          {settled}
        </p>
      ) : (
        <fieldset className="scope-selection-controls" disabled={locked}>
          <legend className="visually-hidden">{label(question)}</legend>
          {scope ? (
            <>
              <p className="clarification-group-prompt">
                {t('clarificationGroup.scopePrompt', { max: scope.max_selected })}
              </p>
              <div className="clarification-group-options">
                {scope.parts.map((part) => (
                  <label className="clarification-group-option" key={part.index}>
                    <input
                      type="checkbox"
                      checked={draft.selected.includes(part.index)}
                      disabled={
                        !draft.selected.includes(part.index) &&
                        draft.selected.length >= scope.max_selected
                      }
                      onChange={(event) =>
                        onChange({
                          selected: event.target.checked
                            ? [...draft.selected, part.index]
                            : draft.selected.filter((index) => index !== part.index),
                        })
                      }
                    />
                    <span>{label(part.question, question)}</span>
                  </label>
                ))}
              </div>
            </>
          ) : (
            <>
              <div className="clarification-group-prompt">
                <AskedWords text={words} />
              </div>
              {/* With nothing to choose there is only the answer to write. */}
              {asked.options.length > 0 && (
                <div
                  className="clarification-group-options"
                  role="radiogroup"
                  aria-label={askedLead(words)}
                >
                  {asked.options.map((option, index) => (
                    <label className="clarification-group-option" key={index}>
                      <input
                        type="radio"
                        name={name}
                        checked={draft.choice === index}
                        onChange={() => onChange({ choice: index })}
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
                      name={name}
                      checked={draft.choice === 'text'}
                      onChange={() => onChange({ choice: 'text' })}
                    />
                    <span>
                      <strong>
                        <PenLine size={13} aria-hidden="true" /> {t('clarify.ownWords')}
                      </strong>
                    </span>
                  </label>
                </div>
              )}
              {shared}
              {draft.choice === 'text' && (
                <OwnWordsField
                  rows={3}
                  label={t('clarify.meaningOf', { term: asked.term })}
                  hint={asked.options.length ? undefined : t(ownWordsHint(asked))}
                  text={draft.text}
                  onChange={(text) => onChange({ text })}
                />
              )}
              {about.keepable ? (
                <label className="clarify-remember clarification-group-remember">
                  <input
                    type="checkbox"
                    checked={draft.remember}
                    onChange={(event) => onChange({ remember: event.target.checked })}
                  />
                  <span>
                    <strong>{t('clarify.remember', { term: asked.term })}</strong>
                    <small>{t('clarify.rememberHint')}</small>
                  </span>
                </label>
              ) : (
                <p className="clarification-group-note">
                  {t(about.proposal ? 'clarify.assumptionHint' : 'clarify.forThisQuestion')}
                </p>
              )}
            </>
          )}
        </fieldset>
      )}
    </>
  );
}
