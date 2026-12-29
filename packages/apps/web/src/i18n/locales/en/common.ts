import type { Messages } from '../../messages';
import type ko from '../ko/common';

export default {
  refusalParameters: {
    period: 'period',
    partition: 'partition',
    referenceDay: 'reference day',
    timeGrain: 'time grain',
    share: 'share',
    cumulative: 'running total',
    sum: 'sum',
    dimension: 'dimension',
    measure: 'measure',
    condition: 'condition',
    none: 'none',
    unanswerable: 'This question cannot be answered.',
    nextPeriodUnavailable:
      ' The following period is not available yet. Ask about a completed period.',
  },
  toEnd: 'Jump to the newest',
  textLimit: {
    count: '{{length}} / {{limit}} characters',
    over: 'This is {{length}} characters. Shorten it to {{limit}} or fewer to send it.',
  },
  textPreparing: 'Translation in preparation',
  textPreparingNote:
    'The words in this language are still being prepared; shown in their original language.',
  language: { label: 'Display language' },
  theme: { label: 'Display theme', system: 'System', light: 'Light', dark: 'Dark' },
  loading: 'Loading',
  points: '{{value}} pp',
  justNow: 'just now',
  close: 'Close',
  configFailed: 'Could not load the settings: {{message}}',
  shell: {
    projectList: 'Projects',
    allProjects: 'All projects',
    backToProjects: 'Back to all projects: {{name}}',
    brand: 'Knoria projects',
  },
  account: {
    theme: 'Theme',
    language: 'Language',
    label: 'Account: {{name}}',
    signOut: 'Sign out',
  },
  auth: { failed: 'Sign-in failed: {{message}}', signingIn: 'Signing in', again: 'Sign in again' },
  load: { failed: "Couldn't load this", retry: 'Try again' },
  notFound: {
    title: 'There is no page here',
    body: 'The address may have changed, the project may have been deleted, or you may not have access to it.',
    home: 'Go to all projects',
  },
  crashed: {
    title: 'Something went wrong drawing this page',
    body: 'Reloading usually fixes it. If it keeps happening, report it with this address.',
    reload: 'Reload',
    windowTitle: 'Something went wrong drawing this window',
    windowBody:
      'Close it and the project works as before. If it keeps happening, report it with this address.',
  },
  refused: {
    incomplete: 'What arrived was incomplete. Load it again.',
    baseMoved:
      'The knowledge moved from v{{base_version}} to v{{active_version}}. Check again what this changes, then apply it.',
    impactStale:
      'The knowledge became v{{active_version}} after the impact was checked. Check it again.',
    editInvalid: 'Not applied: some metrics do not compute on the source. {{problems}}',
    verifyRetry:
      'Not applied: the source could not answer the check just now. Apply it again in a moment.',
    verifyTooMany:
      'One apply checks at most {{most}} metrics ({{edited}} here). Apply them in parts.',
  },
  agentError: {
    failed: 'The agent could not complete its run.',
    timeLimit: 'The execution time limit was reached.',
    contextLimit: 'The context limit for this question was reached.',
    modelCallLimit: 'The model call limit was reached.',
    toolCallLimit: 'The tool call limit was reached.',
    questionLimit: 'The data question limit for this turn was reached.',
    responseLimit: 'The model response length limit was reached.',
    scopeChanged: 'The answer was stopped because the data access scope changed.',
    knowledgeChanged: 'The knowledge version changed. Please ask a new question to check again.',
    clarificationScopeChanged: 'The data access scope for the clarification changed.',
    choiceMissing: 'The choice needed to continue could not be found.',
    evidenceMissing: 'The evidence for part of the answer could not be verified.',
  },
  job: {
    deadlinePassed:
      'It did not finish within its time limit and is taken as stopped. Please try again.',
    startFailed: 'It could not be started. Please try again in a moment.',
    cancelled: 'Not analyzed: its import was cancelled while it waited its turn.',
    budgetReached:
      'Not read: its import reached its model cost cap. The documents read before it are kept.',
    outOfScope: 'That table is outside what you can read.',
    scopeTooFine:
      'What you can read is set too finely to be held, so questions cannot be answered. Tell the project owner.',
    transcriptionOff:
      'Not analyzed: audio and video transcription is off for this project. The project owner can turn it on in the project settings.',
    notTranscribable:
      'This recording format cannot be transcribed. Upload it as MP4, MP3, WAV, M4A, FLAC or WebM.',
    noTranscriber: 'Audio and video cannot be transcribed in this environment.',
  },
  upload: {
    failed: 'Upload failed ({{status}})',
    disconnected: 'The connection dropped during the upload.',
  },
  landing: {
    title: 'Data into knowledge, questions into answers',
    pitch:
      'Knoria analyses your tables and documents into your project’s knowledge, and answers questions from it. Every answer shows what it read and how it counted.',
    chip: {
      knowledge: 'Knowledge it builds',
      ask: 'Ask in your own words',
      basis: 'Answers with their basis',
    },
    signIn: 'Sign in to start',
    going: 'Going to sign-in',
    footer: 'Answers from knowledge, with their basis.',
  },
} satisfies Messages<typeof ko>;
