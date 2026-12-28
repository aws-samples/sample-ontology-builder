import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { vi } from 'vitest';
import i18n from '../../i18n';
import { initialKnowledge, knowledgeApi, type TextForm } from '../../lib/knowledge';
import { VersionChanges } from './VersionChanges';

const form = (label: string): TextForm => ({
  label,
  description: '',
  synonyms: [],
  origin: 'generated',
  basis: '',
  needs_review: false,
});

test('history summary and paged list follow language changes and search translated metric names', async () => {
  const snapshot = initialKnowledge('p');
  snapshot.metrics = Array.from({ length: 21 }, (_, index) => ({
    id: `address:${index}`,
    name: `address_count_${index}`,
    label: `주소 수 ${index}`,
    description: '',
    synonyms: [],
    table: 'addresses',
    aggregation: 'count',
    target_column: null,
    filters: [],
    time_column: null,
    unknowns: [],
    status: 'valid',
    problems: [],
    proposed: null,
    i18n: { en: form(`Address count ${index}`), ja: form(`住所数 ${index}`) },
  }));
  const reached = snapshot.metrics.map((metric) => ({
    id: metric.id,
    label: metric.label,
    kind: 'metric' as const,
    how: 'changed' as const,
    through: '',
  }));
  const changes = vi.spyOn(knowledgeApi, 'versionChanges').mockResolvedValue({
    version: {
      version: 5,
      status: 'published',
      applied: 'automatic',
      tables: 0,
      joins: 0,
      metrics: 21,
      valid_metrics: 21,
      graph_loaded: true,
      origin: 'analysis:test',
      created_at: '2026-10-22T00:00:00Z',
    },
    previous: 4,
    sources: [],
    reached,
  });
  const user = userEvent.setup();
  await i18n.changeLanguage('ja');
  try {
    const { container } = render(
      <QueryClientProvider client={new QueryClient()}>
        <VersionChanges
          projectId="p"
          version={5}
          current={5}
          canEdit={false}
          snapshot={snapshot}
          onSettled={() => {}}
        />
      </QueryClientProvider>,
    );
    expect(await screen.findByText(/住所数 0 · 住所数 1/)).toBeInTheDocument();
    // How many changed follows how the version came to be, in one sentence of text: apart,
    // a narrow window started a line with the dot between them.
    const total = container.querySelector('.version-total')!;
    expect(total.parentElement).toHaveTextContent(/^データ分析.*21 件/);
    await user.click(screen.getByRole('button', { name: 'すべて表示' }));
    const names = () =>
      Array.from(container.querySelectorAll('.version-change-name strong'), (el) => el.textContent);
    expect(names()).toHaveLength(20);
    expect(names()[0]).toBe('住所数 0');
    await user.click(screen.getByRole('button', { name: '次のページ' }));
    expect(names()).toEqual(['住所数 20']);
    await act(() => i18n.changeLanguage('en'));
    expect(names()).toEqual(['Address count 20']);
    const search = screen.getByRole('searchbox');
    await user.type(search, 'Address count 3');
    expect(names()).toEqual(['Address count 3']);
    // A historical ID and its original label remain accessible, without replacing the title.
    const detail = container.querySelector('details')!;
    await user.click(detail.querySelector('summary')!);
    expect(within(detail).getByText('address:3')).toBeVisible();
    expect(within(detail).getByText('주소 수 3')).toBeVisible();
    await user.clear(search);
    await user.type(search, '주소 수 3');
    expect(names()).toEqual(['Address count 3']);
    await act(() => i18n.changeLanguage('ko'));
    expect(names()).toEqual(['주소 수 3']);
  } finally {
    changes.mockRestore();
    await act(() => i18n.changeLanguage('ko'));
  }
});
