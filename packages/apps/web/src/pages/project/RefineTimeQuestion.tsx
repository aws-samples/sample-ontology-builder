import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { TextLimit } from '../../components/TextLimit';
import { withinQuestionLimit } from '../../lib/question-limit';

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
  // Asked as a question: within its limit, never cut; past it, it waits to be shortened.
  const unsendable =
    sent || !text.trim() || text.trim() === question.trim() || !withinQuestionLimit(text);
  return (
    <form
      className="answer-refine-time"
      onSubmit={(event) => {
        event.preventDefault();
        if (unsendable) return;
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
          onChange={(event) => setText(event.target.value)}
        />
      </label>
      <TextLimit text={text} />
      <p className="field-hint">{t('answer.refineTimeHint')}</p>
      <button type="submit" className="draft-button" disabled={unsendable}>
        {t(sent ? 'answer.refineTimeSent' : 'answer.refineTimeSend')}
      </button>
    </form>
  );
}
