import type { Messages } from '../../messages';
import type ko from '../ko/projects';

export default {
  loading: 'プロジェクトを読み込み中',
  heading: 'ナレッジをつなぎ、答えを見つけましょう。',
  lede: 'データ・文書・API をひとつの文脈にまとめ、質問を根拠のある答えへとつなげます。',
  new: '新しいプロジェクト',
  settings: 'プロジェクト設定',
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
    namePlaceholder: '例: 売上・顧客分析',
    nameHint: '一緒に使う人がわかりやすい名前にしてください。',
    description: '説明',
    descriptionPlaceholder: '例: 製品ごとの売上、購入顧客、在庫の流れについて質問します。',
    descriptionHint:
      '何を知りたいかを書いておくと、同僚がこのプロジェクトを理解しやすくなります。あとで変更できます。',
    languages: 'ナレッジの言語',
    languagesHint:
      '分析が名前・説明・別名を書く言語です。意味は一度だけ分析し、他の言語は同じナレッジの翻訳として持ちます。画面の言語は各自で選びます。',
    languageRequired: '言語を1つ以上選択してください。',
    languageAll: 'すべて (韓国語・英語・日本語)',
    languageKo: '韓国語',
    languageEn: '英語',
    languageJa: '日本語',
    baseLocked:
      '分析は最初に決めた基本言語({{language}})で書き続けます。選んだ言語はその知識から作り、画面の言語に合わせて表示します。',
    nextTitle: '作成したあとは',
    next: {
      connect: {
        title: 'データを接続',
        caption:
          'Glue・S3 Tables・リレーショナルDB・CSV を接続すると、テーブルを分析してナレッジを作ります',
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
    edit: '{{name}} を編集',
    editShort: '編集',
    delete: '{{name}} を削除',
    deleteShort: '削除',
    open: 'プロジェクト {{name}} を開く',
    openShort: '開く',
    noDescription: 'まだ説明がありません。',
    updatedWhen: '{{when}}に更新',
    role: { owner: 'オーナー', editor: '編集者', viewer: '閲覧のみ' },
  },
  edit: {
    title: 'プロジェクトを編集',
    submit: '保存',
    saving: '保存しています',
    transcribe: '音声・動画の文字起こし',
    transcribeHint:
      '音声・動画ドキュメントの発話を AWS Transcribe で文字に起こし、ほかのドキュメントと同じように分析します。オフにすると音声・動画ドキュメントは分析しません。',
    transcribeOwner: 'プロジェクトのオーナーだけが変更できます。',
  },
  remove: {
    title: 'プロジェクトを削除',
    warning: 'プロジェクト「{{name}}」を削除します。元に戻せません。',
    what: {
      knowledge: 'ナレッジのすべてのバージョン、ナレッジグラフ、レビュー待ちの提案',
      sources: '接続情報と分析結果、アップロードしたCSVと取り込んだテーブル、文書とその分析',
      questions: '質問と回答、Knoria AI との会話',
    },
    kept: '接続したデータベース（Glue・S3 Tables・リレーショナルDB）のデータは読み取っただけなので、そのまま残ります。',
    type: '削除するにはプロジェクト名「{{name}}」を入力してください',
    submit: '完全に削除',
    deleting: '削除しています',
  },
} satisfies Messages<typeof ko>;
