import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Select } from '../../components/Select';
import { evaluationKeys, evaluationsApi, type ReferenceCase } from '../../lib/evaluations';
import type { Change, KnowledgeSnapshot } from '../../lib/knowledge';

export type LaunchSettings = {
  model: string;
  candidate: string;
  compare: boolean;
  scanGiB: string;
  /** A stored prompt set's id (from the prompt screen); empty for the one applied now. */
  promptSet: string;
};

export const launchDefaults: LaunchSettings = {
  model: '',
  candidate: '',
  compare: false,
  scanGiB: '10',
  promptSet: '',
};

const SET_ID = /^[0-9a-f]{64}$/;

/** The run settings for the chosen reference questions, and the button that starts the run. */
export function EvaluationLaunch({
  projectId,
  snapshot,
  chosen,
  changes,
  applies,
  models,
  settings,
  onSettings,
  onStarted,
}: {
  projectId: string;
  snapshot?: KnowledgeSnapshot;
  chosen: Pick<ReferenceCase, 'id' | 'revision'>[];
  changes: Change[];
  applies: string[];
  models: { id: string; label: string }[];
  settings: LaunchSettings;
  onSettings: (next: LaunchSettings) => void;
  onStarted: (runId: string) => void;
}) {
  const { t } = useTranslation('evaluation');
  const cache = useQueryClient();
  const { model, candidate, compare, scanGiB } = settings;
  const promptSet = settings.promptSet.trim();
  const promptSetValid = !promptSet || SET_ID.test(promptSet);
  const set = (patch: Partial<LaunchSettings>) => onSettings({ ...settings, ...patch });
  const budget = Number(scanGiB);
  const start = useMutation({
    mutationFn: () =>
      evaluationsApi.start(projectId, {
        case_ids: chosen.map((c) => c.id),
        case_revisions: Object.fromEntries(chosen.map((c) => [c.id, c.revision])),
        model_id: model,
        candidate_model_id: candidate,
        compare,
        changes,
        applies,
        base_version: snapshot?.version,
        max_scan_bytes: Math.round(budget * 1024 ** 3),
        ...(promptSet ? { prompt_set: promptSet } : {}),
      }),
    onSuccess: (run) => {
      onStarted(run.id);
      void cache.invalidateQueries({ queryKey: evaluationKeys.all(projectId) });
    },
  });
  return (
    <section className="evaluation-launch" aria-label={t('launch')}>
      <header>
        <h3>{t('launch')}</h3>
        <span>{t('selected', { count: chosen.length })}</span>
      </header>
      <div className="evaluation-launch-fields">
        <label>
          <span>{t('model')}</span>
          <Select value={model} onChange={(e) => set({ model: e.target.value })}>
            <option value="">{t('defaultModel')}</option>
            {models.map((m) => (
              <option key={m.id} value={m.id}>
                {m.label}
              </option>
            ))}
          </Select>
        </label>
        <label>
          <span>{t('candidateModel')}</span>
          <Select value={candidate} onChange={(e) => set({ candidate: e.target.value })}>
            <option value="">{t('sameModel')}</option>
            {models.map((m) => (
              <option key={m.id} value={m.id}>
                {m.label}
              </option>
            ))}
          </Select>
        </label>
        <label>
          <span>{t('scanBudget')}</span>
          <input
            type="number"
            min={0.01}
            max={100}
            step={0.1}
            value={scanGiB}
            onChange={(e) => set({ scanGiB: e.target.value })}
          />
        </label>
      </div>
      <label className="evaluation-launch-prompt-set">
        <span>{t('promptSet')}</span>
        <input
          value={settings.promptSet}
          placeholder={t('promptSetHint')}
          spellCheck={false}
          aria-invalid={!promptSetValid || undefined}
          onChange={(e) => set({ promptSet: e.target.value })}
        />
        {!promptSetValid && <small className="form-error">{t('promptSetInvalid')}</small>}
      </label>
      <label className="reference-checkbox">
        <input
          type="checkbox"
          checked={compare}
          onChange={(e) => set({ compare: e.target.checked })}
        />
        {t('compare')}
      </label>
      <footer>
        <p className="field-hint">{t('live')}</p>
        <Button
          disabled={
            chosen.length === 0 ||
            !snapshot ||
            start.isPending ||
            !(budget > 0 && budget <= 100) ||
            !promptSetValid
          }
          onClick={() => start.mutate()}
        >
          {t(start.isPending ? 'starting' : 'run')}
        </Button>
      </footer>
      {start.error && (
        <p role="alert" className="form-error">
          {start.error.message}
        </p>
      )}
    </section>
  );
}
