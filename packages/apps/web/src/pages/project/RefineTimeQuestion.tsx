import { useState } from 'react';
import { useTranslation } from 'react-i18next';

/** The person edits the requested meaning; a refused time expression never changes itself. */
export function RefineTimeQuestion({
  question,
  onAsk,
}: {
  question: string;
  onAsk: (question: string) => void;
}) {
  const { t } = useTranslation('project');
  const [text, setText] = useState(question);
  const [sent, setSent] = useState(false);
  return (
    <form
      className="answer-refine-time"
      onSubmit={(event) => {
        event.preventDefault();
        if (sent || !text.trim() || text.trim() === question.trim()) return;
        setSent(true);
        onAsk(text.trim());
      }}
    >
      <label className="field">
        <span>{t('answer.refineTime')}</span>
        <textarea
          value={text}
          disabled={sent}
          rows={3}
          maxLength={4000}
          onChange={(event) => setText(event.target.value)}
        />
      </label>
      <p className="field-hint">{t('answer.refineTimeHint')}</p>
      <button
        type="submit"
        className="draft-button"
        disabled={sent || !text.trim() || text.trim() === question.trim()}
      >
        {t(sent ? 'answer.refineTimeSent' : 'answer.refineTimeSend')}
      </button>
    </form>
  );
}
