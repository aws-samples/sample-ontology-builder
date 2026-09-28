import i18n from '../i18n';

// The codes a job's error is given when it stopped without saying why
// (knoria_api/deadlines.py): said in the reader's language. Any other error is the
// job's own words.
const CODES: Record<string, 'deadlinePassed' | 'startFailed'> = {
  'job.deadline_passed': 'deadlinePassed',
  'job.start_failed': 'startFailed',
};

export function jobError(error: string): string {
  const code = CODES[error];
  return code ? i18n.t(`common:job.${code}`) : error;
}
