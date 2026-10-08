import { render, screen, within } from '@testing-library/react';
import { expect, test } from 'vitest';
import type { DocumentRecord } from '../../lib/documents';
import { DocumentWorking } from './DocumentWorking';

test('a document being read says how far it has come: its stage on the rail, each piece read marked', () => {
  const doc = {
    id: 'd1',
    status: 'processing',
    stage: 'extract',
    segments: 12,
    extracted: 5,
    analysis_version: null,
    started_at: new Date(Date.now() - 74_000).toISOString(),
  } as DocumentRecord;
  const { container } = render(
    <DocumentWorking
      doc={doc}
      previous={false}
      showingPrevious={false}
      onShowPrevious={() => {}}
    />,
  );
  const working = screen.getByRole('region', { name: '분석하는 중' });
  expect(within(working).getByText('조각 5 / 12 읽음')).toBeInTheDocument();
  expect(within(working).getByRole('status')).toHaveTextContent('내용 읽기');
  expect(container.querySelectorAll('.rail-stations [data-state="done"]')).toHaveLength(1);
  expect(container.querySelectorAll('.document-working-units i')).toHaveLength(12);
  expect(container.querySelectorAll('.document-working-units i[data-read]')).toHaveLength(5);
  expect(within(working).getByText(/경과 1:1[45]/)).toBeInTheDocument();
  // A first analysis has nothing before it to look at.
  expect(within(working).queryByRole('button')).toBeNull();
});
