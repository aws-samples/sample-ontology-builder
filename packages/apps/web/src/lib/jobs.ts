import i18n from '../i18n';
import ko from '../i18n/locales/ko/common';

// The codes a job's error is given when it stopped without saying why
// (application/analysis/deadlines.py), and the codes a question is refused with, written before
// the refusal's words as "[code] words" (core: scope_policy.PolicyRefused and the
// engine's scope): said in the reader's language. An error with a code this screen does
// not know is its own words, without the code; any other error is the job's own words.
const CODES: Record<
  string,
  'deadlinePassed' | 'startFailed' | 'cancelled' | 'budgetReached' | 'outOfScope' | 'scopeTooFine'
> = {
  'job.deadline_passed': 'deadlinePassed',
  'job.start_failed': 'startFailed',
  'job.cancelled': 'cancelled',
  'job.budget_reached': 'budgetReached',
  'source.out_of_scope': 'outOfScope',
  'scope.policy_too_large': 'scopeTooFine',
};

// Older and current agent turns store these application messages as Korean text.
// Resolve only exact known messages at display time so saved conversations also follow
// language changes. Unknown errors retain their original diagnostic information.
const AGENT_ERRORS = new Map<string, keyof typeof ko.agentError>(
  Object.entries(ko.agentError).map(([key, text]) => [text, key as keyof typeof ko.agentError]),
);

const CODED = /^\[([a-z_]+(?:\.[a-z_]+)+)\]\s*([\s\S]*)$/;

export function jobError(error: string): string {
  const agentError = AGENT_ERRORS.get(error);
  if (agentError) return i18n.t(`common:agentError.${agentError}`);
  const [, code, words] = CODED.exec(error) ?? [null, error, error];
  const known = CODES[code];
  return known ? i18n.t(`common:job.${known}`) : words;
}
