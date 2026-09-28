import type { Messages } from '../../messages';
import type ko from '../ko/common';

export default {
  toEnd: '最新へ',
  language: { label: '表示言語' },
  loading: '読み込み中',
  close: '閉じる',
  configFailed: '設定を読み込めませんでした: {{message}}',
  shell: {
    allProjects: 'すべてのプロジェクト',
    backToProjects: 'すべてのプロジェクトに戻る: {{name}}',
    brand: 'Knoria プロジェクト',
  },
  account: { label: 'アカウント: {{name}}', signOut: 'ログアウト' },
  auth: { failed: 'ログインに失敗しました: {{message}}', signingIn: 'ログイン中' },
  job: {
    deadlinePassed:
      '制限時間内に終わらなかったため、中断したものとみなします。もう一度お試しください。',
    startFailed: '開始できませんでした。しばらくしてからもう一度お試しください。',
  },
  upload: {
    failed: 'アップロードに失敗しました ({{status}})',
    disconnected: 'アップロード中に接続が切れました。',
  },
} satisfies Messages<typeof ko>;
