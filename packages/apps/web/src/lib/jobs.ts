import i18n from '../i18n';
import ko from '../i18n/locales/ko/common';
import { serverMessage } from './server-messages';

// The codes a job's error is given when it stopped without saying why
// (application/analysis/deadlines.py), and the codes a question is refused with, written before
// the refusal's words as "[code] words" (core: scope_policy.PolicyRefused and the
// engine's scope): said in the reader's language. An error with a code this screen does
// not know is its own words, without the code; any other error is the job's own words.
const CODES: Record<
  string,
  | 'deadlinePassed'
  | 'startFailed'
  | 'cancelled'
  | 'budgetReached'
  | 'outOfScope'
  | 'scopeTooFine'
  | 'transcriptionOff'
  | 'notTranscribable'
  | 'noTranscriber'
> = {
  'job.deadline_passed': 'deadlinePassed',
  'job.start_failed': 'startFailed',
  'job.cancelled': 'cancelled',
  'job.budget_reached': 'budgetReached',
  'source.out_of_scope': 'outOfScope',
  'scope.policy_too_large': 'scopeTooFine',
  // A recording not analyzed (application/documents/document_pipeline.py transcribe).
  'document.transcription_off': 'transcriptionOff',
  'document.not_transcribable': 'notTranscribable',
  'document.no_transcriber': 'noTranscriber',
};

// Older and current agent turns store these application messages as Korean text.
// Resolve only exact known messages at display time so saved conversations also follow
// language changes. Unknown errors retain their original diagnostic information.
const AGENT_ERRORS = new Map<string, keyof typeof ko.agentError>(
  Object.entries(ko.agentError).map(([key, text]) => [text, key as keyof typeof ko.agentError]),
);

const CODED = /^\[([a-z_]+(?:\.[a-z_]+)+)\]\s*([\s\S]*)$/;

/** A host message, read after its "[code] " if it has one. */
const hostMessage = (text: string): string | undefined =>
  serverMessage(CODED.exec(text)?.[2] ?? text) ?? serverMessage(text);

export function jobError(error: string): string {
  const agentError = AGENT_ERRORS.get(error);
  if (agentError) return i18n.t(`common:agentError.${agentError}`);
  const [, code, words] = CODED.exec(error) ?? [null, error, error];
  const known = CODES[code];
  if (known) return i18n.t(`common:job.${known}`);
  // The words after a code first: a template opening with a value would take the code in.
  const translated = hostMessage(error);
  if (translated !== undefined) return translated;
  // A recognized host message after a prefix: the exception type a worker keeps with a
  // failure ("ValueError: …"), or a change set's title an edit's refusal names ("title:
  // [join.column] …"). The prefix stays as written unless it is a host message itself;
  // unrecognized diagnostics remain intact.
  for (let at = words.indexOf(': '); at > 0; at = words.indexOf(': ', at + 1)) {
    const message = hostMessage(words.slice(at + 2));
    if (message !== undefined) {
      const prefix = words.slice(0, at);
      return `${serverMessage(prefix) ?? prefix}: ${message}`;
    }
  }
  return words;
}
