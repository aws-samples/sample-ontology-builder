import { keys } from '../../lib/query-keys';
import { useId, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { ApiError, request } from '../../lib/api';
import { Dialog } from '../../components/Dialog';
import { LoadError } from '../../components/LoadError';
import { isAccessError } from '../../lib/query-access';
import './knowledge-review-tools.css';

type Label = { left: string; right: string; expected: string; reason: string };
type Context = {
  definitions: Record<string, { name: string; label: string }[]>;
  labels: Label[];
  next: string | null;
};
type Report = {
  key: string;
  report: { labelled: number; precision: number; false_same: number; retrieval_recall: number };
};

export function KnowledgeReviewTools({ projectId }: { projectId: string }) {
  const { t } = useTranslation('review');
  const client = useQueryClient();
  const root = `/projects/${encodeURIComponent(projectId)}/knowledge/review`;
  const nameHint = useId();
  const [open, setOpen] = useState(false);
  const [after, setAfter] = useState('');
  const [title, setTitle] = useState('');
  const [selection, setSelection] = useState<Record<string, string[]>>({});
  const [assetText, setAssetText] = useState('');
  const [fileError, setFileError] = useState('');
  const [importCount, setImportCount] = useState(0);
  const [synthetic, setSynthetic] = useState(true);
  const [maxCases, setMaxCases] = useState(10);
  const reconcile = useMutation({
    mutationFn: async () => {
      let after = '';
      let matched = 0;
      while (true) {
        const page = await request<{ matched: number; next: string | null }>(`${root}/reconcile`, {
          method: 'POST',
          body: JSON.stringify({ after }),
        });
        matched += page.matched;
        if (page.next == null) break;
        if (page.next <= after) throw new Error(t('registry.failed'));
        after = page.next;
      }
      return matched;
    },
    onSuccess: () => client.invalidateQueries({ queryKey: keys.review.cases(projectId) }),
  });
  const context = useQuery({
    queryKey: keys.review.tools(projectId, after),
    queryFn: () => request<Context>(`${root}/tools-context?after=${encodeURIComponent(after)}`),
    enabled: open,
    retry: false,
  });
  const policy = useQuery({
    queryKey: keys.review.automation(projectId),
    queryFn: () =>
      request<{ revision: number; policy: { enabled: boolean; evaluation_key: string } | null }>(
        `${root}/automation`,
      ),
    enabled: open,
    retry: false,
  });
  const evaluate = useMutation({
    mutationFn: () =>
      request<Report>(`${root}/recommendation-evaluations`, {
        method: 'POST',
        body: JSON.stringify({
          title,
          labels: context.data!.labels.slice(0, 3),
          synthetic,
          semantic: true,
        }),
      }),
  });
  const automation = useMutation({
    mutationFn: (enabled: boolean) =>
      request(`${root}/automation`, {
        method: 'PUT',
        body: JSON.stringify({
          enabled,
          revision: policy.data!.revision,
          kinds: ['term', 'concept', 'relation'],
          scopes: [{}],
          max_cases: maxCases,
          evaluation_key: evaluate.data?.key ?? policy.data?.policy?.evaluation_key ?? '',
        }),
      }),
    onSuccess: () => policy.refetch(),
  });
  const run = useMutation({
    mutationFn: (dry_run: boolean) =>
      request<{ applied: number; items: { candidate_id: string; reason: string }[] }>(
        `${root}/automation/run`,
        { method: 'POST', body: JSON.stringify({ dry_run }) },
      ),
    // A run that applied cases published knowledge: the cases and the knowledge read again.
    onSuccess: async (_, dry_run) => {
      if (dry_run) return;
      await Promise.all([
        client.invalidateQueries({ queryKey: keys.review.all(projectId) }),
        client.invalidateQueries({ queryKey: keys.knowledge.all(projectId) }),
      ]);
    },
  });
  const exportAsset = useMutation({
    mutationFn: () =>
      request<{ asset: { title: string } }>(`${root}/assets/export`, {
        method: 'POST',
        body: JSON.stringify({ title, selected: selection }),
      }),
    onSuccess: ({ asset }) => {
      const url = URL.createObjectURL(
        new Blob([JSON.stringify(asset, null, 2)], { type: 'application/json' }),
      );
      const link = document.createElement('a');
      link.href = url;
      link.download = `${asset.title}.json`;
      link.click();
      URL.revokeObjectURL(url);
    },
  });
  const importAsset = useMutation({
    mutationFn: async () => {
      const body = JSON.stringify(JSON.parse(assetText));
      const ids = new Set<string>();
      let start = 0;
      setImportCount(0);
      while (true) {
        const page = await request<{ candidate_ids: string[]; next?: number | null }>(
          `${root}/assets/import?start=${start}`,
          { method: 'POST', body },
        );
        page.candidate_ids.forEach((id) => ids.add(id));
        setImportCount(ids.size);
        if (page.next == null) break;
        if (page.next <= start) throw new Error(t('registry.failed'));
        start = page.next;
      }
      return { candidate_ids: [...ids] };
    },
    onSuccess: () => client.invalidateQueries({ queryKey: keys.review.cases(projectId) }),
  });
  // Only the kinds that hold something: an empty box with a heading says nothing to choose.
  const definitions = Object.entries(context.data?.definitions ?? {}).filter(
    ([, values]) => values.length > 0,
  );
  const denied = context.error instanceof ApiError && context.error.status === 403;
  const error =
    context.error ??
    policy.error ??
    evaluate.error ??
    automation.error ??
    run.error ??
    reconcile.error ??
    exportAsset.error ??
    importAsset.error;
  const accessError = [
    context.error,
    policy.error,
    evaluate.error,
    automation.error,
    run.error,
    reconcile.error,
    exportAsset.error,
    importAsset.error,
  ].find(isAccessError);
  const retryAccess = () => {
    void Promise.all([context.refetch(), policy.refetch()]).then((results) => {
      if (!results.every((result) => result.isSuccess)) return;
      evaluate.reset();
      automation.reset();
      run.reset();
      reconcile.reset();
      exportAsset.reset();
      importAsset.reset();
    });
  };
  return (
    <>
      <Button variant="secondary" aria-haspopup="dialog" onClick={() => setOpen(true)}>
        {t('registry.tools')}
      </Button>
      <Dialog
        open={open}
        title={t('registry.tools')}
        onClose={() => setOpen(false)}
        className="knowledge-review-tools-dialog"
      >
        <section className="knowledge-review-tools-body" aria-label={t('registry.tools')}>
          {accessError ? (
            <LoadError
              error={denied ? new Error(t('registry.ownerOnly')) : accessError}
              onRetry={retryAccess}
            />
          ) : (
            <>
              {error && <p role="alert">{String(error)}</p>}
              <h3>{t('registry.tidy')}</h3>
              <p>{t('registry.tidyNote')}</p>
              <Button
                variant="secondary"
                disabled={reconcile.isPending}
                onClick={() => reconcile.mutate()}
              >
                {t('registry.reconcile')}
              </Button>
              {reconcile.data != null && (
                <p role="status">{t('registry.reconciled', { count: reconcile.data })}</p>
              )}
              <h3>{t('registry.assets')}</h3>
              <p>{t('registry.assetNote')}</p>
              <label>
                {t('registry.packageTitle')}
                <input
                  value={title}
                  aria-describedby={nameHint}
                  onChange={(event) => setTitle(event.target.value)}
                />
              </label>
              <p id={nameHint}>{t('registry.nameHint')}</p>
              {context.data && definitions.length === 0 && <p>{t('registry.noDefinitions')}</p>}
              {definitions.map(([kind, values]) => (
                <fieldset key={kind}>
                  <legend>
                    {t(`registry.assetKinds.${kind as 'concepts' | 'relations' | 'terms'}`)}
                  </legend>
                  {values.map((value) => (
                    <label key={value.name}>
                      <input
                        type="checkbox"
                        checked={selection[kind]?.includes(value.name) ?? false}
                        onChange={(event) =>
                          setSelection((previous) => ({
                            ...previous,
                            [kind]: event.target.checked
                              ? [...(previous[kind] ?? []), value.name]
                              : (previous[kind] ?? []).filter((name) => name !== value.name),
                          }))
                        }
                      />
                      {value.label}
                    </label>
                  ))}
                </fieldset>
              ))}
              <Button
                variant="secondary"
                disabled={!title.trim() || exportAsset.isPending}
                onClick={() => exportAsset.mutate()}
              >
                {t('registry.exportAsset')}
              </Button>
              <label>
                {t('registry.importAsset')}
                <input
                  type="file"
                  disabled={importAsset.isPending}
                  accept=".json,application/json"
                  onChange={async (event) => {
                    const file = event.target.files?.[0];
                    if (!file) return;
                    importAsset.reset();
                    setImportCount(0);
                    try {
                      if (file.size > 5_000_000) throw new Error(t('registry.fileTooLarge'));
                      const text = await file.text();
                      JSON.parse(text);
                      setAssetText(text);
                      setFileError('');
                    } catch (error) {
                      setFileError(String(error));
                      setAssetText('');
                    }
                  }}
                />
              </label>
              {fileError && <p role="alert">{fileError}</p>}
              <Button
                variant="secondary"
                disabled={!assetText || importAsset.isPending}
                onClick={() => importAsset.mutate()}
              >
                {t('registry.sendAsset')}
              </Button>
              {importAsset.data && (
                <p role="status">
                  {t('registry.imported', { count: importAsset.data.candidate_ids.length })}
                </p>
              )}
              {importAsset.isPending && (
                <p role="status">{t('registry.imported', { count: importCount })}</p>
              )}
              <h3>{t('registry.evaluate')}</h3>
              <p>{t('registry.evaluationNote')}</p>
              {context.data?.labels.length === 0 && <p>{t('registry.noLabels')}</p>}
              <ul>
                {context.data?.labels.slice(0, 3).map((label) => (
                  <li key={`${label.left}:${label.right}`}>{label.reason}</li>
                ))}
              </ul>
              <label>
                <input
                  type="checkbox"
                  checked={synthetic}
                  onChange={(event) => setSynthetic(event.target.checked)}
                />
                {t('registry.synthetic')}
              </label>
              <Button
                variant="secondary"
                disabled={!title.trim() || !context.data?.labels.length || evaluate.isPending}
                onClick={() => evaluate.mutate()}
              >
                {t('registry.runEvaluation')}
              </Button>
              <Button
                variant="secondary"
                disabled={!context.data?.next}
                onClick={() => setAfter(context.data?.next ?? '')}
              >
                {t('registry.nextLabels')}
              </Button>
              {after && (
                <Button variant="secondary" onClick={() => setAfter('')}>
                  {t('registry.first')}
                </Button>
              )}
              {evaluate.data && (
                <p role="status">{t('registry.evaluationResult', evaluate.data.report)}</p>
              )}
              <h3>{t('registry.automation')}</h3>
              <p>{t('registry.automationNote')}</p>
              <label>
                {t('registry.maxCases')}
                <input
                  type="number"
                  min={1}
                  max={100}
                  value={maxCases}
                  onChange={(event) => setMaxCases(Number(event.target.value))}
                />
              </label>
              <Button
                variant="secondary"
                disabled={
                  !policy.data ||
                  automation.isPending ||
                  (!policy.data.policy?.enabled && !evaluate.data)
                }
                onClick={() => automation.mutate(!policy.data?.policy?.enabled)}
              >
                {t(
                  policy.data?.policy?.enabled
                    ? 'registry.disableAutomation'
                    : 'registry.enableAutomation',
                )}
              </Button>
              <Button
                variant="secondary"
                disabled={!policy.data?.policy?.enabled || run.isPending}
                onClick={() => run.mutate(true)}
              >
                {t('registry.previewAutomation')}
              </Button>
              <Button
                variant="secondary"
                disabled={!policy.data?.policy?.enabled || run.isPending}
                onClick={() => run.mutate(false)}
              >
                {t('registry.runAutomation')}
              </Button>
              {run.data && (
                <p role="status">
                  {t('registry.automationResult', {
                    count: run.data.items.length,
                    applied: run.data.applied,
                  })}
                </p>
              )}
            </>
          )}
        </section>
      </Dialog>
    </>
  );
}
