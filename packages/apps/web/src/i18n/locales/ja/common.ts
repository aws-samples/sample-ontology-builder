import type { Messages } from '../../messages';
import type ko from '../ko/common';

export default {
  refusalParameters: {
    period: '期間',
    partition: 'パーティション',
    referenceDay: '基準日',
    timeGrain: '時間粒度',
    share: '割合',
    cumulative: '累計',
    sum: '合計',
    dimension: '集計軸',
    measure: '測定値',
    condition: '条件',
    none: 'なし',
    unanswerable: 'この質問には回答できません。',
    nextPeriodUnavailable:
      ' 次の期間のデータはまだありません。終了した期間について質問してください。',
  },
  toEnd: '最新へ',
  textLimit: {
    count: '{{length}} / {{limit}}文字',
    over: '{{length}}文字です。{{limit}}文字以内に短くすると送信できます。',
  },
  textPreparing: '翻訳を準備中',
  textPreparingNote: 'この言語の文言はまだ準備中です。元の言語で表示しています。',
  language: { label: '表示言語' },
  theme: { label: '表示テーマ', system: 'システム', light: 'ライト', dark: 'ダーク' },
  loading: '読み込み中',
  points: '{{value}}ポイント',
  justNow: 'たった今',
  close: '閉じる',
  configFailed: '設定を読み込めませんでした: {{message}}',
  shell: {
    projectList: 'プロジェクト一覧',
    allProjects: 'すべてのプロジェクト',
    backToProjects: 'すべてのプロジェクトに戻る: {{name}}',
    brand: 'Knoria プロジェクト',
  },
  account: {
    theme: 'テーマ',
    language: '言語',
    label: 'アカウント: {{name}}',
    signOut: 'ログアウト',
  },
  auth: {
    failed: 'ログインに失敗しました: {{message}}',
    signingIn: 'ログイン中',
    again: 'もう一度ログイン',
  },
  load: { failed: '読み込めませんでした', retry: '再試行' },
  notFound: {
    title: 'このページはありません',
    body: 'アドレスが変わったか、プロジェクトが削除されたか、閲覧権限がない可能性があります。',
    home: 'すべてのプロジェクトへ',
  },
  crashed: {
    title: '画面の表示中に問題が発生しました',
    body: '再読み込みでほとんど直ります。続く場合はこのアドレスと一緒にお知らせください。',
    reload: '再読み込み',
    windowTitle: 'このウィンドウの表示中に問題が発生しました',
    windowBody:
      'ウィンドウを閉じればプロジェクトはそのまま使えます。続く場合はこのアドレスと一緒にお知らせください。',
  },
  refused: {
    incomplete: '受け取ったデータが不完全です。もう一度読み込んでください。',
    baseMoved:
      'ナレッジが v{{base_version}} から v{{active_version}} に変わりました。何が変わるかを確認し直してから適用してください。',
    impactStale:
      '影響を確認した後にナレッジが v{{active_version}} に変わりました。もう一度確認してください。',
    editInvalid: 'ソースで確認できない指標があるため適用しませんでした。{{problems}}',
    verifyRetry:
      'ソースが今は確認に応答できないため適用しませんでした。しばらくしてからもう一度適用してください。',
    verifyTooMany:
      '一度に確認できる指標は {{most}} 件までです({{edited}} 件)。分けて適用してください。',
  },
  agentError: {
    failed: 'エージェントの実行を完了できませんでした。',
    timeLimit: '実行時間の上限に達しました。',
    contextLimit: 'この質問のコンテキスト上限に達しました。',
    modelCallLimit: 'モデルの呼び出し回数の上限に達しました。',
    toolCallLimit: 'ツールの呼び出し回数の上限に達しました。',
    questionLimit: 'このターンのデータ質問数の上限に達しました。',
    responseLimit: 'モデルの応答の長さが上限に達しました。',
    scopeChanged: 'データへのアクセス範囲が変わったため、回答を中断しました。',
    knowledgeChanged: 'ナレッジのバージョンが変わりました。新しい質問で再度確認してください。',
    clarificationScopeChanged: '確認質問のデータへのアクセス範囲が変わりました。',
    choiceMissing: '続行に必要な選択肢が見つかりません。',
    evidenceMissing: '回答の一部の根拠を確認できませんでした。',
  },
  job: {
    deadlinePassed:
      '制限時間内に終わらなかったため、中断したものとみなします。もう一度お試しください。',
    startFailed: '開始できませんでした。しばらくしてからもう一度お試しください。',
    cancelled: '順番を待つ間に取り込みが取り消されたため、分析していません。',
    budgetReached:
      '取り込みのモデル費用が上限に達したため読んでいません。それまでに読んだ文書はそのまま残します。',
    outOfScope: '読める範囲の外のテーブルです。',
    scopeTooFine:
      '読めるテーブルの範囲が細かすぎて守れないため、質問に答えられません。プロジェクトの所有者に知らせてください。',
    transcriptionOff:
      'このプロジェクトは音声・動画の文字起こしがオフのため分析していません。プロジェクトのオーナーが設定でオンにすると分析します。',
    notTranscribable:
      'この形式の録音は文字起こしできません。MP4、MP3、WAV、M4A、FLAC、WebM でアップロードしてください。',
    noTranscriber: 'この環境では音声・動画を文字起こしできません。',
  },
  upload: {
    failed: 'アップロードに失敗しました ({{status}})',
    disconnected: 'アップロード中に接続が切れました。',
  },
  landing: {
    title: 'データを知識に、質問を答えに',
    pitch:
      'テーブルと文書を分析してプロジェクトの知識にまとめ、その知識で質問に答えます。どの答えも、何を読みどう数えたかを一緒に示します。',
    chip: { knowledge: '分析して積む知識', ask: '言葉で聞く質問', basis: '根拠つきの答え' },
    signIn: 'ログインして始める',
    going: 'ログイン画面へ移動中',
    footer: '知識から生まれた答えを、根拠とともに。',
  },
} satisfies Messages<typeof ko>;
