import type { Messages } from '../../messages';
import type ko from '../ko/common';

export default {
  toEnd: 'Jump to the newest',
  language: { label: 'Display language' },
  loading: 'Loading',
  close: 'Close',
  configFailed: 'Could not load the settings: {{message}}',
  shell: {
    allProjects: 'All projects',
    backToProjects: 'Back to all projects: {{name}}',
    brand: 'Knoria projects',
  },
  account: { label: 'Account: {{name}}', signOut: 'Sign out' },
  auth: { failed: 'Sign-in failed: {{message}}', signingIn: 'Signing in' },
  job: {
    deadlinePassed:
      'It did not finish within its time limit and is taken as stopped. Please try again.',
    startFailed: 'It could not be started. Please try again in a moment.',
  },
  upload: {
    failed: 'Upload failed ({{status}})',
    disconnected: 'The connection dropped during the upload.',
  },
} satisfies Messages<typeof ko>;
