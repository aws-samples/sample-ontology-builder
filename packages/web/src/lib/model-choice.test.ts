import { expect, test } from 'vitest';
import { chosenModel } from './model-choice';
import { asShown, type Question, type QuestionOptions } from './questions';

const options: QuestionOptions = {
  models: [
    { id: 'm-default', label: 'Default', kind: 'balanced' },
    { id: 'm-fast', label: 'Fast', kind: 'fast' },
  ],
  default_model: 'm-default',
  stop: true,
};

test('the model picked is asked with while it is offered; else the default; none read: none', () => {
  expect(chosenModel(options, 'm-fast')).toBe('m-fast');
  expect(chosenModel(options, 'm-gone')).toBe('m-default');
  expect(chosenModel(options, null)).toBe('m-default');
  expect(chosenModel(undefined, 'm-fast')).toBeUndefined();
});

test('a running question whose stop is recorded is shown stopped; any other as it is', () => {
  const running = { id: 'q1', status: 'running', stage: 'queryspec', step: 'query' } as Question;
  expect(asShown(running)).toBe(running);
  expect(asShown({ ...running, cancel_requested: true })).toMatchObject({
    status: 'cancelled',
    stage: '',
    step: '',
  });
  const answered = { ...running, status: 'answered', cancel_requested: true } as Question;
  expect(asShown(answered)).toBe(answered);
});
