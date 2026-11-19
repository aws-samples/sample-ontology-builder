import { GitCompareArrows } from 'lucide-react';
import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { diffHunks, lineDiff } from '../../lib/line-diff';
import { keptParts, type PromptRefusal } from '../../lib/prompt-screen';

/** Why a save refused this prompt, in plain words, with the parts its text must keep. */
export function useRefusalText() {
  const { t } = useTranslation('prompts');
  return (reason: PromptRefusal, base: string) => {
    const kept = keptParts(base);
    const parts = (reason === 'includes' ? kept.includes : kept.placeholders).join(', ');
    return t(`reasons.${reason}`, { parts });
  };
}

/** One prompt's text, edited in place or compared line by line with the repository's. */
export function PromptEditor({
  name,
  base,
  text,
  deployed,
  edited,
  unsaved,
  refusal,
  diff,
  onDiff,
  onChange,
  onDiscard,
}: {
  name: string;
  /** The text in the set shown. */
  base: string;
  /** The text as edited here (the set's when unchanged). */
  text: string;
  /** The deployment's text, once read (for the comparison). */
  deployed: string | undefined;
  edited: boolean;
  unsaved: boolean;
  refusal: PromptRefusal | undefined;
  diff: boolean;
  onDiff: (on: boolean) => void;
  onChange: (text: string) => void;
  onDiscard: () => void;
}) {
  const { t } = useTranslation('prompts');
  const said = useRefusalText();
  const kept = keptParts(base);
  const keep = [...kept.placeholders, ...kept.includes];
  return (
    <section className="prompt-editor" aria-label={name}>
      <header>
        <code className="prompt-editor-name">{name}</code>
        <span className="prompt-marks">
          {unsaved && <span data-mark="unsaved">{t('marks.unsaved')}</span>}
          {edited && <span data-mark="edited">{t('marks.edited')}</span>}
        </span>
        <span className="prompt-editor-tools">
          {unsaved && (
            <Button variant="ghost" onClick={onDiscard}>
              {t('discard')}
            </Button>
          )}
          <label className="prompt-switch">
            <input
              type="checkbox"
              role="switch"
              checked={diff}
              onChange={(event) => onDiff(event.target.checked)}
            />
            <span className="prompt-switch-track" aria-hidden="true" />
            <span>{t('diff')}</span>
          </label>
        </span>
      </header>
      {diff ? (
        <LineDiffView before={deployed} after={text} />
      ) : (
        <textarea
          className="prompt-editor-text"
          aria-label={name}
          spellCheck={false}
          value={text}
          onChange={(event) => onChange(event.target.value)}
        />
      )}
      {refusal && (
        <p role="alert" className="form-error">
          {said(refusal, base)}
        </p>
      )}
      {keep.length > 0 && <p className="field-hint">{t('keep', { parts: keep.join(' ') })}</p>}
    </section>
  );
}

function LineDiffView({ before, after }: { before: string | undefined; after: string }) {
  const { t } = useTranslation('prompts');
  const { t: common } = useTranslation();
  const hunks = useMemo(
    () => (before === undefined ? [] : diffHunks(lineDiff(before, after))),
    [before, after],
  );
  if (before === undefined) return <p className="prompt-diff-empty">{common('loading')}</p>;
  if (before === after)
    return (
      <div className="prompt-diff-same" role="status">
        <span className="prompt-diff-same-mark" aria-hidden="true">
          <GitCompareArrows size={22} strokeWidth={1.6} />
        </span>
        <strong>{t('noDiff')}</strong>
        <span>{t('noDiffHint')}</span>
        <span className="prompt-diff-same-size">
          {t('textSize', { lines: after.split('\n').length, chars: after.length })}
        </span>
      </div>
    );
  const added = hunks.filter((hunk) => hunk.op === 'add').length;
  const removed = hunks.filter((hunk) => hunk.op === 'del').length;
  return (
    <>
      <p className="prompt-diff-summary">
        <span data-op="add">+{added}</span>
        <span data-op="del">−{removed}</span>
        {t('changedLines')}
      </p>
      <pre className="prompt-diff" aria-label={t('diff')}>
        {hunks.map((hunk, at) =>
          hunk.op === 'skip' ? (
            <span key={at} data-op="skip">
              {t('sameLines', { count: hunk.count })}
            </span>
          ) : (
            <span key={at} data-op={hunk.op}>
              {hunk.op === 'add' ? '+ ' : hunk.op === 'del' ? '- ' : '  '}
              {hunk.text}
            </span>
          ),
        )}
      </pre>
    </>
  );
}
