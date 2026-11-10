import { useTranslation } from 'react-i18next';
import type { Answer, Fallthrough } from '../../lib/questions';
import { jobError } from '../../lib/jobs';
import { sayNote, sayNoteText } from '../../lib/notes';
import { sayRefusal } from '../../lib/refusals';

/** The paths that did not answer, and why. */
export function Fallthroughs({
  passed,
  answer,
  error,
}: {
  passed: Fallthrough[];
  answer: Answer;
  error: string;
}) {
  const { t } = useTranslation('project');
  const { t: tn } = useTranslation('notes');
  const { t: tr } = useTranslation('refusals');
  const refusal = sayRefusal(tr, answer.refusal);
  return (
    <ul className="answer-fallthrough">
      {passed.map((f) => (
        <li key={f.engine}>
          <strong>{t(`paths.engine.${f.engine}`)}</strong>
          <span>
            {t(`paths.kind.${f.kind}`, { defaultValue: f.kind })}
            {f.shape ? ` · ${f.shape}` : ''}
          </span>
          {/* An attempt whose words a later path's SQL contradicts is said neutrally. */}
          {f.shown ? (
            <small>{sayNote(tn, f.shown)}</small>
          ) : (
            f.reason && (
              <small>
                {refusal &&
                f.code === answer.refusal?.code &&
                (f.reason === answer.message || f.reason === error)
                  ? refusal
                  : jobError(sayNoteText(tn, f.reason, answer.notes))}
              </small>
            )
          )}
        </li>
      ))}
    </ul>
  );
}
