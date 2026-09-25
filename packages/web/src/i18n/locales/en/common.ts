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
  upload: {
    failed: 'Upload failed ({{status}})',
    disconnected: 'The connection dropped during the upload.',
  },
} satisfies Messages<typeof ko>;
