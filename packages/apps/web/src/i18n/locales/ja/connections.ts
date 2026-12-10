import type { Messages } from '../../messages';
import type ko from '../ko/connections';

export default {
  back: '戻る',
  cancel: 'キャンセル',
  details: '詳細',
  engine: {
    postgresql: 'PostgreSQL',
    mysql: 'MySQL',
    sqlserver: 'SQL Server',
    redshift: 'Redshift',
  },
  kind: {
    aurora: 'Aurora',
    rds: 'RDS',
    redshift: 'Redshift',
    'redshift-serverless': 'Redshift Serverless',
  },
  service: {
    secretsmanager: 'Secrets Manager',
    s3: 'S3',
    glue: 'Glue',
  },
  pick: {
    title: '接続するDBを選んでください',
    intro:
      'KnoriaがこのAWSアカウントで見つけたDBです。1つ選ぶと、接続に必要なものはKnoriaが用意します。',
    loading: 'アカウントのDBを探しています',
    failed: 'DBの一覧を取得できませんでした。',
    retry: 'もう一度探す',
    empty:
      'このアカウントで接続できるDBが見つかりませんでした。KnoriaはAurora・RDS(PostgreSQL・MySQL・SQL Server)とRedshiftを探します。',
    version: 'バージョン {{version}}',
    connect: 'このDBを接続',
    connectNamed: '{{name}}を接続',
    manual: '詳細設定(直接入力)',
    manualHint: 'Athenaのデータソースを作成済みなら、そのカタログ名で接続します。',
    ownerOnly:
      'KnoriaにDB接続を作ってもらうには、すべてのデータを見られるプロジェクトのオーナーである必要があります。自分で作ったAthenaカタログなら今すぐ接続できます。',
    resume: '作成中の接続',
    resumeOpen: '続きを見る',
    resumeState: {
      provisioning: '作成中',
      ready: 'スキーマ選択待ち',
      failed: '失敗',
    },
  },
  account: {
    title: 'どのDBアカウントで読み取りますか?',
    database: 'データベース名',
    databaseHint: 'DBの中で読み取るデータベースです。見つかった値を入れてあります。',
    secrets: 'Secrets Managerにあるアカウント',
    managed: 'DBが管理する管理者シークレット',
    found: 'このDBを指すシークレット',
    noSecrets:
      'このDBを指すシークレットが見つかりませんでした。新しいDBユーザーで接続してください。',
    newUser: '新しいDBユーザーで接続',
    newUserCaption: 'ユーザー名とパスワードを入れると、KnoriaがSecrets Managerに保存します。',
    username: 'ユーザー名',
    password: 'パスワード',
    passwordHint: 'パスワードはSecrets Managerにだけ保存され、画面に再び表示されません。',
    recommend:
      '読み取り専用のDBユーザーをおすすめします。DB管理者として下のSQLを実行してユーザーを作り、その名前とパスワードを入れてください。',
    sql: '読み取り専用ユーザーを作るSQL({{engine}})',
    copySql: 'SQLをコピー',
    next: 'チェックする',
  },
  review: {
    title: '接続前のチェック',
    intro:
      '接続に必要なものを確認しました。アカウントで変更が必要なものは、同意いただいたものだけKnoriaが作ります。',
    checking: 'チェックしています',
    failed: 'チェックできませんでした。',
    retry: 'もう一度チェック',
    ok: '準備済み',
    needed: '必要',
    check: {
      db_port: {
        admitted: 'DBのセキュリティグループがコネクタの接続を許可しています。',
        not_admitted: 'DBのセキュリティグループがコネクタをブロックしています。',
      },
      reach: {
        nat: '{{service}}にNATゲートウェイ経由で届きます。',
        endpoint: '{{service}}にVPCエンドポイント経由で届きます。',
        no_endpoint: '{{service}}に届きません。エンドポイントを作成します。',
        endpoint_closed:
          '{{service}}エンドポイントのセキュリティグループがコネクタをブロックしています。',
      },
      secret: {
        own: 'Knoriaが保存する新しいシークレットで接続します。',
        read_consent: 'Knoriaがこのシークレットを読み取ります。',
        none: 'DBアカウントが選ばれていません。',
      },
      other: '確認結果: {{reason}}',
    },
    change: {
      rule: '{{target}}にインバウンドルールを追加: TCP {{port}}、送信元はコネクタのセキュリティグループ({{from}})',
      interface:
        '{{target}}に{{service}}のインターフェイスエンドポイントを作成(サブネット {{subnet}}、プライベートDNS有効)',
      gateway: '{{target}}にS3ゲートウェイエンドポイントを作成(ルートテーブル {{routeTable}})',
      secret: 'コネクタがこのシークレットの値を読み取ります: {{target}}',
      secretKey: '暗号化キー {{key}} で復号します。',
    },
    cost: {
      interface: '時間単位の料金がかかります(エンドポイントごと、リージョン料金)。',
      gateway: 'S3ゲートウェイエンドポイントは無料です。',
    },
    agree: {
      db_rule: 'ルール追加に同意',
      endpoint_rule: 'ルール追加に同意',
      endpoint: 'エンドポイント作成に同意',
      secret_read: 'シークレットの読み取りに同意',
    },
    agreeAll: 'すべてに同意',
    remaining: '同意が必要な変更が{{count}}件残っています。',
    allAgreed: 'すべての変更に同意しました。',
    noChanges: 'アカウントで変更するものはありません。',
    network: 'VPC {{vpc}} · サブネット {{subnet}}({{zone}})',
    host: '接続先 {{host}}:{{port}}',
    groups: 'DBのセキュリティグループ {{groups}}',
    time: '接続の作成には通常2〜4分かかります。',
    connect: '接続',
    starting: '接続を開始しています',
    changed:
      'その間にアカウントの状態が変わったため、チェック表を作り直しました。もう一度確認してください。',
  },
  refused: {
    no_secret: 'DBアカウントを選んでください。',
    no_database: 'データベース名を入れてください。',
    db_not_found: 'このDBが見つからなくなりました。一覧を更新してください。',
    password_unreadable:
      'パスワードを読み取れなかったため、何も作成していません。Knoriaの画面でパスワードを入力し直して接続してください。',
  },
  progress: {
    title: '接続を作成しています',
    note: '通常2〜4分かかり、Athenaカタログの手順が最も長くかかります。ウィンドウを閉じても作成は続き、もう一度開くと続きを見られます。',
    loading: '接続の状態を読み込んでいます',
    lost: '接続が見つかりません。すでに削除された可能性があります。',
    step: {
      security_group: 'コネクタのセキュリティグループを作成',
      db_rule: 'DBのセキュリティグループにルールを追加',
      endpoints: 'VPCエンドポイントを準備',
      secret: 'DBアカウントのシークレットを準備',
      connector_role: 'コネクタのロールを作成',
      glue_connection: 'Glue接続を作成',
      catalog: 'Athenaカタログとコネクタを作成',
      reader_role: '読み取りロールを作成',
      verify: 'DBに接続してスキーマを確認',
    },
    state: {
      pending: '待機',
      running: '実行中',
      done: '完了',
      skipped: '不要',
      failed: '失敗',
      undone: '取り消し済み',
    },
    failed: '接続を作成できませんでした。',
    cleaned: 'それまでに作ったものはすべて元に戻しました。',
    leftover:
      '作ったものの一部をまだ削除できていません。「削除」を押してもう一度片付けてください。',
    deleting: '接続を削除しています',
    retry: 'もう一度試す',
    remove: '削除',
    removing: '削除しています',
    code: 'エラーコード',
    error: {
      access_denied:
        'Knoriaにこの操作の権限がありません。インストールの権限境界を確認してください。',
      limit:
        'アカウントのサービスクォータに達しました。使っていないリソースを整理するか、クォータを引き上げてください。',
      endpoint_failed: 'VPCエンドポイントを作成できませんでした。',
      endpoint_timeout: 'VPCエンドポイントが時間内に準備できませんでした。',
      catalog_failed: 'Athenaカタログ(コネクタ)を作成できませんでした。',
      catalog_timeout: 'Athenaカタログが時間内に作成されませんでした。',
      unreachable_db:
        'コネクタがDBに接続できませんでした。ユーザー名・パスワードとデータベース名を確認してください。',
      in_use: 'まだ使われているため削除できませんでした。少し後にもう一度削除してください。',
      catalog_delete_failed: 'Athenaカタログを削除できませんでした。',
      catalog_delete_timeout: 'Athenaカタログが時間内に削除されませんでした。',
      unknown: '予期しない問題で止まりました。',
    },
  },
  ready: {
    title: '接続できました。取り込むスキーマを選んでください',
    schema: 'スキーマ',
    none: '読み取れるスキーマがありません。DBユーザーの権限を確認してください。',
    name: 'ソース名',
    firstQuery:
      '最初の分析の最初のクエリは、DBとコネクタの起動のため40〜70秒ほどかかることがあります。',
    start: '分析を開始',
    saving: '保存しています',
  },
} satisfies Messages<typeof ko>;
