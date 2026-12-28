import { useQuery } from '@tanstack/react-query';
import { ChevronRight, Sparkles } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Dialog } from '../../components/Dialog';
import { locale } from '../../i18n';
import { fallthroughsApi, type PassedOnGroup, type PassedOnReport } from '../../lib/fallthroughs';
import { keys } from '../../lib/query-keys';
import { ReviewLoading } from './ReviewLoading';
import './passed-on.css';

/** Where a question went: answered by the QuerySpec, or passed on and answered, or not. */
export const PATHS = ['queryspec', 'ontop', 'direct', 'none'] as const;
export type PathTaken = (typeof PATHS)[number];

/** What engineers call a way of answering, beside the plain words for it. */
const ENGINE: Partial<Record<PathTaken, string>> = { queryspec: 'QuerySpec', ontop: 'Ontop' };

const pathOf = (engine: string): PathTaken =>
  engine === 'ontop' || engine === 'direct' ? engine : 'none';

/** How many of the questions asked went each way. */
export function pathsTaken(report: PassedOnReport): Record<PathTaken, number> {
  const taken: Record<PathTaken, number> = { queryspec: 0, ontop: 0, direct: 0, none: 0 };
  for (const group of report.groups) {
    for (const [engine, count] of Object.entries(group.answered_by)) taken[pathOf(engine)] += count;
  }
  taken.queryspec = Math.max(0, report.asked - report.passed_on);
  return taken;
}

/**
 * The questions the QuerySpec passed on to Ontop or to SQL the model wrote, in words an
 * administrator reads: the engines' own names stand small behind them. Above, where
 * every question asked went, as one bar. Below, what it could not say, gathered by shape
 * (names that mean one shape gathered as one), the most met first: each a bar as long as
 * how many, in the hues of the paths that answered them, opened to its questions. The
 * first is what the QuerySpec should learn next.
 */
export function FallthroughDialog({
  projectId,
  open,
  onClose,
}: {
  projectId: string;
  open: boolean;
  onClose: () => void;
}) {
  const { t } = useTranslation('project');
  return (
    <Dialog open={open} title={t('passedOn.title')} onClose={onClose} className="passed-on-dialog">
      {open && <FallthroughReport projectId={projectId} />}
    </Dialog>
  );
}

export function FallthroughReport({ projectId }: { projectId: string }) {
  const { t } = useTranslation('project');
  const { t: reviewText } = useTranslation('review');
  const found = useQuery({
    queryKey: keys.fallthroughs(projectId, 'merged'),
    queryFn: ({ signal }) => fallthroughsApi.report(projectId, true, signal),
  });
  const report = found.data;
  return (
    <div className="passed-on">
      {found.isFetching && report && (
        <ReviewLoading compact label={reviewText('workspace.loading.refreshing')} />
      )}
      {found.isPending ? (
        <ReviewLoading label={reviewText('workspace.loading.questions')} />
      ) : found.isError ? (
        <p className="form-error" role="alert">
          {found.error.message}
        </p>
      ) : report && report.groups.length > 0 ? (
        <>
          <PathsBar report={report} />
          <section className="passed-on-shapes" aria-labelledby="passed-on-shapes">
            <h3 id="passed-on-shapes">{t('passedOn.shapes')}</h3>
            <ol>
              {[...report.groups]
                .sort((a, b) => b.count - a.count)
                .map((group, i, all) => (
                  <GroupRow
                    key={`${group.kind}:${group.name}`}
                    group={group}
                    first={i === 0}
                    most={all[0].count}
                    index={i}
                  />
                ))}
            </ol>
          </section>
        </>
      ) : (
        <p className="passed-on-empty">{t('passedOn.empty')}</p>
      )}
    </div>
  );
}

/** Every question asked, as one bar split by the path that answered it. */
function PathsBar({ report }: { report: PassedOnReport }) {
  const { t } = useTranslation('project');
  const taken = pathsTaken(report);
  const share = report.asked ? report.passed_on / report.asked : 0;
  const number = (n: number) => n.toLocaleString(locale());
  return (
    <section className="passed-on-paths" aria-labelledby="passed-on-paths">
      <p className="passed-on-hero">
        <strong>{Math.round(share * 100)}%</strong>
        <span id="passed-on-paths">
          {t('passedOn.summary', { asked: number(report.asked), passed: number(report.passed_on) })}
        </span>
      </p>
      <span className="passed-on-bar" aria-hidden="true">
        {PATHS.filter((p) => taken[p] > 0).map((p) => (
          <i key={p} data-path={p} style={{ flexGrow: taken[p] }} />
        ))}
      </span>
      <ul className="passed-on-legend">
        {PATHS.map((p) => (
          <li key={p} data-path={p} data-none={taken[p] === 0 || undefined}>
            <i aria-hidden="true" />
            <span>
              {t(`passedOn.path.${p}`)}
              {ENGINE[p] && <small> ({ENGINE[p]})</small>}
            </span>
            <strong>{number(taken[p])}</strong>
          </li>
        ))}
      </ul>
    </section>
  );
}

function GroupRow({
  group,
  first,
  most,
  index,
}: {
  group: PassedOnGroup;
  first: boolean;
  most: number;
  index: number;
}) {
  const { t } = useTranslation('project');
  const [open, setOpen] = useState(first);
  const kind = t(`paths.kind.${group.kind}`, { defaultValue: group.kind });
  const answered = PATHS.slice(1)
    .map((path) => ({
      path,
      count: Object.entries(group.answered_by)
        .filter(([engine]) => pathOf(engine) === path)
        .reduce((sum, [, n]) => sum + n, 0),
    }))
    .filter((a) => a.count > 0);
  const said = answered.map((a) => `${t(`passedOn.path.${a.path}`)} ${a.count}`).join(', ');
  const examples = `passed-on-examples-${index}`;
  return (
    <li
      className="passed-on-shape"
      data-first={first || undefined}
      style={{ ['--i' as string]: index }}
    >
      <button
        type="button"
        aria-expanded={open}
        aria-controls={examples}
        onClick={() => setOpen((o) => !o)}
      >
        <ChevronRight size={14} className="passed-on-chevron" aria-hidden="true" />
        <span className="passed-on-name">
          <strong>{group.name || kind}</strong>
          <small>
            {first && (
              <span className="passed-on-next">
                <Sparkles size={11} aria-hidden="true" />
                {t('passedOn.next')}
              </span>
            )}
            {group.name && kind}
          </small>
        </span>
        <span className="passed-on-track" aria-hidden="true">
          <span style={{ width: `${(group.count / most) * 100}%` }}>
            {answered.map((a) => (
              <i key={a.path} data-path={a.path} style={{ flexGrow: a.count }} />
            ))}
          </span>
        </span>
        <span className="passed-on-count">
          {t('passedOn.count', { count: group.count })}
          <span className="visually-hidden"> ({said})</span>
        </span>
      </button>
      <ul id={examples} className="passed-on-examples" hidden={!open}>
        {group.examples.map((example) => (
          <li key={example.question_id} data-path={pathOf(example.engine)}>
            <i aria-hidden="true" />
            <span>
              {example.question}
              {example.reason && <small>{example.reason}</small>}
            </span>
          </li>
        ))}
      </ul>
    </li>
  );
}
