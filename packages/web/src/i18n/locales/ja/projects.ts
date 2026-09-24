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
    intro:
      'プロジェクトはひとつの業務領域です。データベースと文書を接続すると、その中の概念と関係がひとつのナレッジにまとまり、そのナレッジの上で質問して根拠のある答えを得られます。',
    name: '名前',
    namePlaceholder: '例: ゲーム売上・ユーザー分析',
    nameHint: '一緒に使う人がわかりやすい名前にしてください。',
    description: '説明',
    descriptionPlaceholder: '例: 各ゲームの売上、課金ユーザー、通貨の流れについて質問します。',
    descriptionHint:
      '何を知りたいかを書いておくと、同僚がこのプロジェクトを理解しやすくなります。あとで変更できます。',
    nextTitle: '作成したあとは',
    next: {
      connect: {
        title: 'データを接続',
        caption: 'Glue・S3 Tables・JDBC・CSV を接続すると、テーブルを分析してナレッジを作ります',
      },
      documents: {
        title: '文書をアップロード',
        caption: 'ポリシーや企画書から概念と定義を取り出し、データにつなげます',
      },
      ask: {
        title: '質問する',
        caption: '言葉で聞くとナレッジを通して SQL で答え、知らない言葉は聞き返して学びます',
      },
    },
    cancel: 'キャンセル',
    submit: '作成',
    creating: '作成中',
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
