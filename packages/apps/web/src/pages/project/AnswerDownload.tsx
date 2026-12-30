import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Download } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { LoaderMark } from '../../components/LoaderMark';
import { fullNumber } from '../../lib/format';
import { jobError } from '../../lib/jobs';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { keys } from '../../lib/query-keys';
import { questionsApi, type Answer, type FullResult } from '../../lib/questions';
import { downloadAnswerCsv } from './AnswerData';

/**
 * The answer's rows as a CSV file: those on the screen, or, where the screen alone cut them,
 * every one of them. An answer of a number of rows the question chose, or of the newest of a
 * series, has all of its rows here already.
 */
export function AnswerDownload({
  projectId,
  questionId,
  answer,
  snapshot,
}: {
  projectId?: string;
  questionId: string;
  answer: Answer;
  snapshot?: KnowledgeSnapshot;
}) {
  const { t } = useTranslation('project');
  const shown = () => downloadAnswerCsv(answer, snapshot);
  if (projectId && answer.notes.some((note) => note.code === 'answer.truncated')) {
    return <WholeDownload {...{ projectId, questionId, answer }} onShown={shown} />;
  }
  return (
    <button type="button" aria-label={t('desk.csv')} title={t('desk.csv')} onClick={shown}>
      <Download size={14} />
      CSV
    </button>
  );
}

// How often a file being made is asked about: every row of an answer takes seconds to minutes.
const EVERY_MS = 2_000;

/** Begins the download of a file by its address, which answers as an attachment: the page stays. */
function save({ url, filename }: FullResult) {
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.rel = 'noreferrer';
  link.click();
}

/** Every row of a cut answer: asked for, waited for or stopped, and downloaded once it is made. */
function WholeDownload({
  projectId,
  questionId,
  answer,
  onShown,
}: {
  projectId: string;
  questionId: string;
  answer: Answer;
  /** Downloads the rows on the screen, where there is no file of them all. */
  onShown: () => void;
}) {
  const { t } = useTranslation('project');
  const client = useQueryClient();
  const queryKey = keys.fullResult(projectId, questionId);
  const button = useRef<HTMLButtonElement>(null);
  // Asked for here and not begun yet: a file made while no one waits for it is not downloaded.
  const wanted = useRef(false);
  const [asked, setAsked] = useState(() => client.getQueryData(queryKey) !== undefined);
  const begin = (found: FullResult) => {
    if (!wanted.current || found.status !== 'ready') return;
    wanted.current = false;
    save(found);
  };
  const state = useQuery({
    queryKey,
    queryFn: ({ signal }) => questionsApi.fullResult(projectId, questionId, signal),
    enabled: asked,
    // What the asking itself answered is not asked again at once.
    staleTime: EVERY_MS,
    refetchInterval: (query) =>
      query.state.data?.status === 'running' && !query.state.error ? EVERY_MS : false,
  });
  const ask = useMutation({
    mutationFn: () => questionsApi.askFullResult(projectId, questionId, answer.columns),
    onSuccess: (found) => {
      client.setQueryData(queryKey, found);
      setAsked(true);
      begin(found);
    },
  });
  const stop = useMutation({
    mutationFn: () => questionsApi.stopFullResult(projectId, questionId),
    onSuccess: (found) => {
      client.setQueryData(queryKey, found);
      // Its own button is gone: the focus goes to the one that asks again.
      button.current?.focus();
    },
  });
  const made = state.data;
  useEffect(() => {
    if (made) begin(made);
  }, [made]);

  const error = ask.error ?? stop.error ?? state.error;
  const making = ask.isPending || (made?.status === 'running' && !error);
  const why = error?.message ?? (made?.status === 'failed' ? jobError(made.error) : '');
  const said = () => {
    if (making) return t('desk.whole.making');
    if (why) return why;
    if (made?.status === 'cancelled') return t('desk.whole.stopped');
    if (made?.status !== 'ready') return '';
    return t('desk.whole.ready', { rows: fullNumber(made.rows ?? 0) });
  };
  const text = said();
  return (
    <>
      <button
        ref={button}
        type="button"
        className="answer-whole"
        title={t('desk.csv')}
        // One at a time, and said so: never disabled, which would take the focus away.
        aria-disabled={making || undefined}
        onClick={() => {
          if (making) return;
          wanted.current = true;
          stop.reset();
          ask.mutate();
        }}
      >
        <Download size={14} />
        {answer.total_rows != null
          ? t('desk.whole.all', { total: fullNumber(answer.total_rows) })
          : t('desk.whole.uncounted')}
      </button>
      <div className="answer-whole-said" data-said={text !== '' || undefined}>
        {making && <LoaderMark />}
        <p role="status">{text}</p>
        {made?.status === 'running' && making && (
          <button
            type="button"
            aria-disabled={stop.isPending || undefined}
            onClick={() => {
              if (stop.isPending) return;
              wanted.current = false;
              stop.mutate();
            }}
          >
            {t('desk.whole.stop')}
          </button>
        )}
        {!making && (why || made?.status === 'cancelled') && (
          <button type="button" onClick={onShown}>
            {t('desk.whole.shown', { shown: fullNumber(answer.rows.length) })}
          </button>
        )}
      </div>
    </>
  );
}
