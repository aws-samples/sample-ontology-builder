import { Code2, Download, GitBranch, ListTree, Table2 } from 'lucide-react';
import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Dialog } from '../../components/Dialog';
import { panelId, TabList, tabId } from '../../components/Tabs';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Question } from '../../lib/questions';
import type { AnswerTrace } from '../source/knowledge-search';
import { SaveReference } from '../evaluation/SaveReference';
import { AnswerData, AnswerNextQuestions, downloadAnswerCsv } from './AnswerData';
import { AnswerProcess } from './AnswerProcess';
import { AnswerBasisContent } from './AnswerBasisDialog';
import { VerifyAnswer } from './AnswerVerification';
import { questionLabels } from './question-labels';
import { SqlDialog } from './SqlDialog';
import './answer-details.css';

export type AnswerDetailsTab = 'data' | 'process' | 'basis';
const TABS = ['data', 'process', 'basis'] as const;
const ICONS = { data: Table2, process: ListTree, basis: GitBranch };

export function hasAnswerDetails(question: Question): boolean {
  return Boolean(
    !question.withheld &&
    !question.cancel_requested &&
    question.status === 'answered' &&
    question.answer?.status === 'answered',
  );
}

type Props = {
  question: Question;
  open: boolean;
  onClose: () => void;
  snapshot?: KnowledgeSnapshot;
  onAsk?: (text: string) => void;
  onCompare?: () => void;
  onVerify?: () => void;
  onOpenKnowledge?: (trace?: AnswerTrace) => void;
  initialTab?: AnswerDetailsTab;
};

/** One readable answer, with its existing data, process, graph and SQL in one modal. */
export function AnswerDetailsDialog(props: Props) {
  if (!props.open || !hasAnswerDetails(props.question)) return null;
  return <Details key={props.question.id} {...props} />;
}

function Details({
  question,
  snapshot,
  onClose,
  onAsk,
  onCompare,
  onVerify,
  onOpenKnowledge,
  initialTab = 'data',
}: Props) {
  const { t } = useTranslation('project');
  const [tab, setTab] = useState<AnswerDetailsTab>(initialTab);
  const ids = useId();
  const answer = question.answer!;
  const sql = answer.sql_pretty || answer.sql || '';
  const [sqlOpen, setSqlOpen] = useState(false);
  const showSql = () => setSqlOpen(true);
  return (
    <Dialog open title={t('details.title')} onClose={onClose} className="answer-details-dialog">
      <div className="answer-details-heading">
        <p>{questionLabels(question.question, snapshot)}</p>
        <span>{t('evidence.version', { version: answer.knowledge_version })}</span>
      </div>
      <TabList
        className="answer-details-tabs"
        label={t('details.title')}
        idBase={ids}
        tabs={TABS}
        value={tab}
        onChange={setTab}
        render={(key) => {
          const Icon = ICONS[key];
          return (
            <>
              <Icon size={16} aria-hidden="true" />
              <span>{t(`details.tabs.${key}`)}</span>
            </>
          );
        }}
      />
      <div
        key={tab}
        className="answer-details-body"
        role="tabpanel"
        id={panelId(ids, tab)}
        aria-labelledby={tabId(ids, tab)}
      >
        {tab === 'data' && (
          <>
            <AnswerData answer={answer} snapshot={snapshot} />
            <VerifyAnswer
              answer={answer}
              verified={Boolean(question.verified_id)}
              onVerify={onVerify}
            />
            {onAsk && (
              <section className="answer-details-next" aria-label={t('details.next')}>
                <h3>{t('details.next')}</h3>
                <AnswerNextQuestions
                  answer={answer}
                  snapshot={snapshot}
                  onAsk={(text) => {
                    onClose();
                    onAsk(text);
                  }}
                />
              </section>
            )}
          </>
        )}
        {tab === 'process' &&
          (answer.spec || answer.engine === 'direct' || answer.engine === 'ontop' ? (
            <AnswerProcess question={question} onCompare={onCompare} />
          ) : (
            <p className="details-empty">{t('details.noProcess')}</p>
          ))}
        {tab === 'basis' && (
          <AnswerBasisContent
            question={question}
            snapshot={snapshot}
            onShowSql={showSql}
            onOpenGraph={(tables, terms) => {
              onClose();
              onOpenKnowledge?.({
                title: questionLabels(question.question, snapshot),
                tables,
                terms,
              });
            }}
          />
        )}
      </div>
      <footer className="answer-details-tools">
        <div>
          <button
            type="button"
            disabled={!answer.columns.length}
            onClick={() => downloadAnswerCsv(answer, snapshot)}
          >
            <Download size={15} aria-hidden="true" />
            {t('desk.csv')}
          </button>
          {sql && (
            <button type="button" onClick={showSql}>
              <Code2 size={15} aria-hidden="true" />
              {t('basis.showSql')}
            </button>
          )}
        </div>
        {onVerify && snapshot && (
          <SaveReference projectId={snapshot.project_id} question={question} />
        )}
      </footer>
      <SqlDialog sql={sql} open={sqlOpen} onClose={() => setSqlOpen(false)} />
    </Dialog>
  );
}
