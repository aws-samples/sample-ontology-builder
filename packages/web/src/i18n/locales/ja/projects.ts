import type { Messages } from '../../messages';
import type ko from '../ko/projects';

export default {
  loading: 'プロジェクトを読み込み中',
  heading: 'ナレッジをつなぎ、答えを見つけましょう。',
  lede: 'データ・文書・API をひとつの文脈にまとめ、質問を根拠のある答えへとつなげます。',
  new: '新しいプロジェクト',
  search: 'プロジェクトを検索',
  searchPlaceholder: '名前または説明で検索',
  clearSearch: '検索をクリア',
  sort: 'プロジェクトの並べ替え',
  sortRecent: '最近の更新',
  sortName: '名前順',
  errorTitle: '確認が必要です',
  retry: '再試行',
  noMatch: '一致するプロジェクトがありません',
  noMatchHint: '別のキーワードを入力してください。',
  create: {
    name: '名前',
    description: '説明',
    cancel: 'キャンセル',
    submit: '作成',
  },
  welcome: {
    greetingName: '{{name}}さん、ようこそ',
    greeting: 'ようこそ',
    title: '最初のプロジェクトを作ってみましょうか？',
    lede: 'プロジェクトにデータベース・CSV・文書・API を接続すると、その中の概念と関係がひとつのナレッジにまとまります。接続したナレッジの上で質問し、根拠のある答えを受け取ってください。',
    create: '最初のプロジェクトを作成',
  },
  card: {
    open: 'プロジェクト {{name}} を開く',
    openShort: '開く',
    noDescription: 'まだ説明がありません。',
    updated: '更新',
  },
} satisfies Messages<typeof ko>;
