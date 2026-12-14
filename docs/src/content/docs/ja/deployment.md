---
title: "クイックデプロイガイド"
description: "AWS CloudShellからdeploy.shとCodeBuildプロジェクトを使って、KnoriaをAWSアカウントにデプロイします"
---

## 概要

Knoriaは、AWS CloudShellでスクリプト`deploy.sh`を1つ実行して、AWSアカウントにデプロイします。このスクリプトはKnoriaのすべてのスタックをそのアカウントに作成します。こうしてデプロイされたKnoria一式を、インストールと呼びます。スクリプトは、新しい空のアカウントへの初回デプロイを想定して作られています。もう一度実行すると、同じインストールが更新されます。

`deploy.sh`はCloudShellでは何もビルドしません。ソースと設定ファイルをアカウント内のデプロイバケット（デプロイに使うファイルを置くS3バケット）にアップロードし、CloudFormationでCodeBuildプロジェクトを作成し、ビルドを1つ開始して追跡します。ビルドが終わると、このCodeBuildプロジェクトのスタック（CodeBuildスタック）を削除します。デプロイをCloudShellではなくCodeBuildプロジェクトで実行する理由は3つあります。

- **CloudShellはビルドするには小さな環境です**。ビルドは複数のコンテナーイメージを作成します。エージェント（steward、evaluator、answerer）を実行する3つのAgentCoreランタイム、OCR関数と文書レンダラー関数（Officeファイルを変換します）、検索バックエンドにLanceDBを選んだ場合の検索サービス、そしてオプションのOntop（質問に答えるときにSPARQLをSQLに変換するトランスレーター）を有効にした場合のOntopのイメージです。一方、CloudShellの環境はvCPUが1つ、メモリが2 GiBしかなく、Dockerイメージを置く領域も限られています。
- **CloudShellセッションは途中で終了します**。CloudShellセッションは、入力のない状態が続くと終了します。CodeBuildのビルドは、セッションが終了しても実行を続けます。
- **イメージはすべてarm64向けです**。CodeBuildのARMビルドマシンは、arm64イメージをエミュレーションなしでそのままビルドします。

ビルドは次のスタックを作成します。名前の中の`<id>`はインストールID（1つのアカウント内のインストールを区別する短い名前）で、表の「アプリのリージョン」はデプロイ時に選ぶリージョンです。

| スタック | リージョン | 内容 |
|---|---|---|
| `Knoria-<id>-Edge` | 常に`us-east-1` | アプリのCloudFrontディストリビューションの前段でリクエストを検査するWAF Web ACL |
| `Knoria-<id>-Data` | アプリのリージョン | DynamoDBテーブル、S3バケット、検索インデックス、リモートMCP（外部のエージェントが接続するMCPサーバー）がトークンの署名と暗号化に使うKMSキー |
| `Knoria-<id>-Graph` | アプリのリージョン | インターネットへの経路がないVPC内のNeptune Serverless（ナレッジグラフ） |
| `Knoria-<id>-Ontop` | アプリのリージョン | オプション（`--with-ontop`）: ECS Fargate上のOntopトランスレーター |
| `Knoria-<id>-App` | アプリのリージョン | Webアプリ（CloudFront）、API、ワーカー（分析、質問、評価を処理する関数）、ステートマシン、AgentCoreランタイム、Cognitoユーザープール、アラーム |

`Knoria-<id>-Edge`は常に`us-east-1`にデプロイされます。CloudFrontに関連付けられるWeb ACLは、このリージョンに作成したものだけだからです。検索に使う埋め込みモデルも、`us-east-1`で呼び出されます。スタックが、このモデルを呼び出すリージョンをこのリージョンに固定しているためです。それ以外はすべて、選択したリージョンにあります。

:::note
初回デプロイには60〜90分かかると見積もられています。誰も利用しなくてもかかる固定費は、月額約$140〜$160と見積もられています。最低容量の1 NCU（Neptuneキャパシティユニット）を維持するNeptune Serverlessと、WAFの費用です。Ontopを加えると、月額約$100増えます。これらはすべて定価ベースの見積もりであり、実測値ではありません。
:::

---

## 前提条件

- アプリを実行するリージョンと、このインストールの名前になるインストールIDを決めます（[リージョンとインストールID](#リージョンとインストールid)）。
- スクリプトを実行する人に、`docs/deployment/iam/deploy-user-policy.json`のポリシー（`<ACCOUNT_ID>`は対象アカウントのIDに置き換えます）または管理者アクセス権を付与します（[必要な権限](./permissions.md)）。
- スクリプトは、CloudShell、またはBash 4以降が使える別のシェルで実行します。macOS標準のBash 3.2はサポートされていません。

### サービスクォータ

| クォータ | コード | 必要な値 |
|---|---|---|
| CodeBuild: concurrently running builds for ARM/Large environment | `L-596BEAB4` | 1以上（デプロイビルド） |
| CodeBuild: concurrently running builds for ARM/Small environment | `L-5ED1D25B` | 1以上（削除ビルド） |
| Lambda: concurrent executions | `L-B99A9384` | 200以上 |

Lambdaのクォータに200以上が必要な理由は次のとおりです。スタックは一部の関数に同時実行数を予約し、Lambdaはアカウントに予約なしの同時実行数を100残しておく必要があります。デプロイの前にアカウントを確認するスクリプト`preflight.sh`（事前チェック）が、スタックの予約する同時実行数をすべて合計し（現在は100）、これに100を加えた200がアカウントの上限の最小値になります。新しいアカウントでは、この上限が10の場合があります。また、新しいアカウントでは、CodeBuildのクォータが1と表示されていても、最初のビルドが`Cannot have more than 0 builds in queue`で拒否される場合があります（[トラブルシューティング](#トラブルシューティング)）。

### Bedrockモデルアクセス

| モデルID | 呼び出すリージョン | 用途 |
|---|---|---|
| `global.anthropic.claude-sonnet-5-5` | アプリのリージョン | 既定のモデル |
| `global.anthropic.claude-opus-5-5` | アプリのリージョン | 人が質問ごとに選べるモデル |
| `global.anthropic.claude-haiku-5-5` | アプリのリージョン | 人が質問ごとに選べるモデル |
| `amazon.nova-2-multimodal-embeddings-v1:0` | `us-east-1` | 文書検索とナレッジ検索のための埋め込み |

アプリが呼び出すのは、表の推論プロファイルを通じたClaudeモデルと、埋め込みモデル1つだけです。新しいアカウントでAnthropicモデルを使うには、Bedrockコンソールでユースケースフォームを一度送信する必要があり、送信が済むまでモデルは応答しません。事前チェックは各モデルに架空の短いメッセージを1つ送るため、フォームが未送信であれば事前チェックで分かります。

---

## デプロイ手順

### ステップ1. CloudShellでGitHubリポジトリをクローンする

デプロイ先のAWSアカウントのコンソールでCloudShellを開き、次のコマンドを実行します。リポジトリが非公開の場合は、先にCloudShellで読み取り権限のあるGitHubアカウントのGit認証を設定してください。

```bash
git clone --depth 1 --branch main https://github.com/aws-samples/sample-ontology-builder.git
cd sample-ontology-builder
```

### ステップ2. 事前チェックを実行する

```bash
bash deploy.sh --preflight
```

事前チェック（`preflight.sh`）は、デプロイの前にアカウントの準備ができているかを確認します。リージョンとインストールIDを尋ねたあとはアカウントの読み取りだけを行い、何も作成も変更もしません。コストがかかるのは、4回の短いモデル呼び出しだけです。出力に`[FAIL]`の行があれば、すべて修正してからもう一度実行します。`[info]`の行は参考情報であり、失敗ではありません。

| セクション | チェック内容 |
|---|---|
| 0. リージョン | リージョンがアカウントで有効になっていること、事前チェックの一覧にある26個のサービスを提供していること（S3 VectorsとAmazon Transcribeは、この一覧にありません）、グラフスタックが固定するエンジンバージョンでNeptune Serverlessを作成できること |
| 1. 実行した人自身の権限 | 事前チェックを実行した人に、`deploy.sh`と`destroy.sh`が自ら実行するアクションの権限があること（[確認方法](./permissions.md#事前チェックが権限を確認する方法)） |
| 2. 組織ポリシー | CodeBuildロール（ビルドが使うIAMロール）が行う操作を拒否する組織ポリシー（AWS OrganizationsのSCP）がないこと |
| 3. Bedrockモデル | Claudeの各推論プロファイルが有効で応答すること、埋め込みモデルが`us-east-1`で応答すること |
| 4. クォータ | 上記のサービスクォータの表にある3つのクォータが、必要な値以上であること |
| 5. CDKブートストラップと既存の名前 | CDKがブートストラップ済みかどうか（CDKがデプロイに使うバケットとロールがあるか）、インストールがどの名前を使うか、同じIDの以前のインストールがAthenaワークグループやCognitoドメインを残しているかどうか |

### ステップ3. デプロイを実行する

`you@example.com`を招待メールの送信先に置き換えてから、次のコマンドを実行します。

```bash
bash deploy.sh --source 'https://github.com/aws-samples/sample-ontology-builder.git#main' --admin-email you@example.com
```

`deploy.sh`は実行時に、`--source`で指定した`main`ブランチをGitHubから改めて取得し、そのコミットをアーカイブします。スクリプトはソースと設定ファイルをデプロイ先アカウントのS3バケットにアップロードし、CodeBuildがそこから読み込んでデプロイします。デプロイされたコミットIDは関数の環境変数`KNORIA_COMMIT`で確認できます。

スクリプトは、リージョン、インストールID、検索バックエンドを尋ねます（[検索バックエンドの選択](#検索バックエンドの選択)）。`--admin-email`は最初のサインインユーザーのメールアドレスで、指定しない場合はスクリプトがメールアドレスも尋ねます。新しいインストールには、このメールアドレスが必要です。

### ステップ4. 確認する

これからデプロイされる内容を確認し、`y`と答えます。この例では、設定、承認に関する注記、コストの見積もりを省略しています。

```
Deploying Knoria into account <account-id>:
  install:  apne2
  region:   ap-northeast-2 (chosen); the CloudFront web ACL (Knoria-apne2-Edge) in us-east-1
  stacks:   Knoria-apne2-Edge, Knoria-apne2-Data, Knoria-apne2-Graph, Knoria-apne2-App
  worker:   Knoria-apne2-Worker (customer roles trust it by name)
  search:   s3vectors
  first sign-in: you <you@example.com>

Deploy? (y/N): y
```

:::caution
ビルドは`cdk deploy`を`--require-approval never`で実行するため、どの変更も改めて確認せずにデプロイします。ここでの`y`は、すべてのスタックのIAMロール、ポリシー、セキュリティグループをまとめて承認することになります。
:::

### ステップ5. 招待を待つ

すべてのスタックがデプロイされると、ビルドは最初のサインインユーザーを作成します。そのユーザーがすでに存在する場合はそのままにし、メールは送信されません。Cognitoが招待をメールで送ります。内容は、アプリのアドレス、ユーザー名、そして最初のサインイン時に変更が必要な一時パスワードです。このメールは、CloudShellセッションが終了していても届きます。

---

## コマンドラインオプション

`deploy.sh`に指定できるオプションです。既定値の列の「尋ねます」は、オプションを指定しない場合にスクリプトがターミナルで値を尋ねるという意味です。

| オプション | 既定値 | 意味 |
|---|---|---|
| `--source LOCATION` | 尋ねます | GitHubリポジトリのブランチまたはタグ（例: `https://github.com/aws-samples/sample-ontology-builder.git#main`）。ローカルのzip（`./knoria.zip`）またはS3オブジェクト（`s3://bucket/key.zip`）も指定できます |
| `--admin-email EMAIL` | 尋ねます。新しいインストールには必要です | 最初のサインインユーザーのメールアドレス。更新時は省略できます |
| `--admin-username NAME` | メールアドレスの`@`より前の部分 | 最初のサインインユーザーのユーザー名: 英字、数字、`.`、`_`、`-` |
| `--env-file FILE` | なし | 既定の設定を上書きする`KNORIA_NAME=value`形式の行を書いたファイル |
| `--alarm-email EMAIL` | `--admin-email`と同じアドレス | アラームのメール送信先 |
| `--mcp-allowed-origins LIST` | 空 | リモートMCPエンドポイントの呼び出しを許可するブラウザーのオリジン（カンマ区切り）。空の場合はどれも許可しません |
| `--with-ontop` | オフ | `Knoria-<id>-Ontop`もデプロイします（`KNORIA_ONTOP=1`） |
| `--search-backend NAME` | 尋ねます（`s3vectors`があらかじめ選択されています） | 検索バックエンド。`s3vectors`、`lancedb`、`opensearch`のいずれか（尋ねません） |
| `--skip-model-smoke WHY` | チェックを実行します | モデルスモークチェック（デプロイの前に、ビルドがこのアカウントのBedrockにテスト用のリクエストを送るチェック）を実行しません。理由の指定が必須です |
| `--ci-skip-reason WHY` | `CloudShell install: no CI pipeline for this source` | CIパイプラインを待たずにデプロイする理由。ビルドログに記録されます |
| `--region REGION` | 尋ねます | アプリのリージョン（尋ねません） |
| `--install-id ID` | 尋ねます（リージョンの短縮コードがあらかじめ選択されています） | インストールID（尋ねません） |
| `--preflight` | | 事前チェック（`preflight.sh`）だけを実行して終了します。事前チェックはアカウントを読み取るだけです |
| `--info` | | デプロイ済みインストールのID、URL、ワーカーロール、MCPの詳細を出力して終了します |
| `--follow` | | 以前の`deploy.sh`が開始したビルドを追跡し、ビルドが終わると、その実行が行うはずだったとおりにCodeBuildスタックを削除してサマリーを出力します |
| `--yes` | 尋ねます | 確認を求めずに進めます |
| `--help`、`-h` | | 使用方法を表示します |

スクリプトが質問できるターミナルがない環境で実行する場合は、`--source`と`--yes`、そして新しいインストールでは`--admin-email`を渡します。このとき、尋ねられなかった値は既定値になります。リージョンはシェルのリージョン、インストールIDはリージョンの短縮コード、検索バックエンドはあらかじめ選択されたものになります。

---

## 既定の設定

設定とは、インストールの機能をオン・オフしたり値を決めたりする、`KNORIA_*`という名前の値です。`deploy.sh`は、設定を`settings.env`としてデプロイバケットに書き込み、ビルドがこのファイルを読み取ります。ビルドはそこから`KNORIA_*`の名前だけを読み取り、内容をシェルのコードとして実行することはありません。初回デプロイでも更新でも、`deploy.sh`は実行のたびに、`--env-file`が別の値を設定していない限り、次の表のスイッチをオンとして書き込みます。

| 設定 | 有効になるもの |
|---|---|
| `KNORIA_SPLIT_QUESTIONS=1` | 独立した計算からなる質問の、部分ごとの回答 |
| `KNORIA_STOP_QUESTIONS=1` | 回答中の質問の停止 |
| `KNORIA_ANSWER_STREAM=1` | Webアプリでの、answererのランタイムからのストリーミング回答 |
| `KNORIA_REALTIME=1` | 開いている画面への変更通知（[リアルタイム通知](./realtime.md)） |
| `KNORIA_FILE_UPLOADS=1` | ファイルアップロードのソース |
| `KNORIA_SOURCE_CONTEXT=1` | ソースの説明資料（データを説明する文書をソースに添付する機能）の新しい下書き |
| `KNORIA_AGENT_CHAT=1` | エージェントチャット（answererエージェントが回答するWebチャット） |
| `KNORIA_SOURCE_MANIFEST_WRITES=1` | ソースマニフェストの書き込み |
| `KNORIA_MEMBERSHIP_WRITES=1` | クエリプランでの新しい所属演算 |
| `KNORIA_MEANING_WRITES=1` | 業務上の意味を結び付ける、またはその結び付けを解除する変更セット |
| `KNORIA_JOIN_WRITES=1` | 人が指定し、データで裏付けられた時点で保持される結合 |

スクリプトは、オプションと質問への答えから決まった値も同じファイルに書き込みます。`KNORIA_INSTALL_ID`、`KNORIA_SEARCH_BACKEND`、`KNORIA_MCP_ALLOWED_ORIGINS`、`KNORIA_CI_SKIP`、`KNORIA_ALARM_EMAIL`、最初のサインインユーザー（`KNORIA_ADMIN_EMAIL`、`KNORIA_ADMIN_USERNAME`）、`--with-ontop`を指定した場合の`KNORIA_ONTOP=1`、`--skip-model-smoke`を指定した場合の`KNORIA_SKIP_MODEL_SMOKE`、そしてLanceDBの場合の`KNORIA_SEARCH_AZ_ID`と、インストールにすでにディレクトリバケットがあるときの`KNORIA_SEARCH_BUCKET_NAME`です。スクリプトが書き込まない設定は、既定値のままです。

設定を変更するには、`KNORIA_NAME=value`形式の行をファイルに書き、その実行と以降のすべての実行で`--env-file`を渡します。設定は毎回新たに書き込まれるため、このファイルを渡さずに実行すると既定値に戻ります。空行と`#`のコメントは読み飛ばされます。`KNORIA_INITIAL_*`、`KNORIA_ADMIN_*`、`KNORIA_INSTALL_ID`の行は無視され、`KNORIA_`で始まらない名前があるとスクリプトは停止します。たとえば、リモートMCPエンドポイント（`/api/mcp`）は既定でオンになっており、`KNORIA_REMOTE_MCP=0`という行でオフにできます（[MCP](./mcp.md)）。

---

## 検索バックエンドの選択

検索バックエンドは、検索インデックスを保存して検索を実行するサービスで、インストールごとに次の3つのうち1つを使います。検索インデックスは、すべてのプロジェクトのナレッジ検索と文書検索のデータを保持します。これは原本ではなくコピーであり、文書バケットとナレッジバージョンが保持する内容から再構築できます。

| バックエンド | デプロイされるもの | コストに関する注記（見積もり） |
|---|---|---|
| `s3vectors`（既定） | `Knoria-<id>-Data`内のS3ベクトルバケット。種類（文書、ナレッジ）とプロジェクトごとにインデックスが1つあります | マネージド型で従量課金。運用するものはありません |
| `lancedb` | S3 Express One Zoneのディレクトリバケット、DynamoDBのコミットロック、検索サービス関数（コンテナーイメージ） | 時間あたりの料金はなく、保存と使用に応じて課金されます |
| `opensearch` | OpenSearch Serverlessのベクトル検索コレクション | 使用中は1時間あたり約$0.59。アイドル時は容量がゼロまで縮小します |

`lancedb`の場合、`deploy.sh`はステップ4の確認の前に、S3 Express One Zoneを提供するアベイラビリティーゾーンを探します。リージョンのゾーンを1つずつ試し、プローブ用の空のバケットを作成してすぐに削除します。ゾーンを自分で指定するには、`--env-file`で`KNORIA_SEARCH_AZ_ID`を設定します。更新時には、インストールが現在使っているバックエンドがあらかじめ選択されています。プロンプトで別のバックエンドを選ぶとインストールの検索インデックスが変わるため、`deploy.sh`は警告します。`--search-backend`を指定した場合は警告しません。詳しくは[検索](./search.md)を参照してください。

---

## リージョンとインストールID

### リージョン

ここでのリージョンは、アプリを実行するリージョン、つまりエッジスタック以外のスタックがデプロイされるリージョンです。`deploy.sh`、`destroy.sh`、`preflight.sh`は、同じ方法でこのリージョンを決定します。`--region`が最優先です。指定がなければ、ターミナルに番号付きのリージョンメニューが表示され、Enterを押すとあらかじめ選択されたリージョンがそのまま使われます。あらかじめ選択されるのは、シェルのリージョン（CloudShellでは、コンソールで表示していたリージョン）、または`destroy.sh`の場合はインストールが見つかったリージョンです。質問できるターミナルがない場合はシェルのリージョン（`AWS_REGION`、なければ`AWS_DEFAULT_REGION`）が使われ、どちらも設定されていなければスクリプトは停止します。

メニューには、一覧を読み取った時点（2026-10-28）で、事前チェックの一覧にあるサービスが提供され、Claudeの推論プロファイルが有効で、Neptune Serverlessを作成できたリージョンが並びます: `ap-northeast-2`、`ap-northeast-1`、`ap-south-1`、`ap-southeast-1`、`ap-southeast-2`、`us-east-1`、`us-east-2`、`us-west-2`、`ca-central-1`、`sa-east-1`、`eu-central-1`、`eu-west-1`、`eu-west-2`、`eu-west-3`、`eu-north-1`。別のリージョン名を入力することもでき、その場合は事前チェックがそのリージョンを確認します。アカウントで有効になっていないリージョンを指定すると、何も作成されないうちにスクリプトが停止します。

### インストールID

インストールIDは、1つのアカウント内のインストールを区別する短い名前です。1つのアカウントには、同じリージョン内であっても複数のインストールを置けます。そのため、インストールが作成するリソースの名前のうち、別のインストールと重なりうる名前には、すべてインストールIDが含まれます。

| ルール | 詳細 |
|---|---|
| 形式 | 英小文字と数字。先頭は英字。2〜12文字 |
| 予約済み | `app`、`data`、`graph`、`ontop`、`edge`、`copy`、`worker`、`codebuild`、`deploy`、`login` |
| 拒否 | `aws`、`amazon`、`cognito`を含むID（Cognitoがそのようなサインインドメインを拒否します） |
| 既定値 | リージョンの短縮コード: `ap-northeast-2`は`apne2`、`us-west-2`は`usw2`、`eu-central-1`は`euc1`、`us-east-1`は`use1` |

同じリージョンに2つ目のインストールを作るには、別のIDを入力します。選択したリージョンにすでにデプロイされているIDを入力すると、スクリプトはそのインストールを更新するかどうかを尋ねます。ワーカーロール（ワーカー関数が使うIAMロール）またはエッジスタックが別のリージョンのインストールに属しているIDは拒否されます。IAMロールの名前はアカウント全体で1つしかなく、エッジスタックは常に同じリージョンにデプロイされるので、この2つの名前はアカウントごとに1つしか存在できないためです。

| 対象 | 名前 |
|---|---|
| スタック | `Knoria-<id>-Edge`、`-Data`、`-Graph`、`-Ontop`、`-App` |
| ワーカーロール（データがあるアカウントの顧客ロールが、この名前を信頼します） | `Knoria-<id>-Worker` |
| Cognitoサインインドメインのプレフィックス | `knoria-login-<id>-<account>` |
| Athenaワークグループ | `knoria-<id>`（アップロードしたファイル）、`knoria-<id>-copy`（コピーしたウェアハウス）、`knoria-<id>-conn`（インストール自身のアカウント内のデータベース接続） |
| AgentCoreランタイム | `knoria_<id>_steward`、`knoria_<id>_evaluator`、`knoria_<id>_answerer` |
| 実行時に作成されるGlueデータベース | `knoria<id>_*`（アップロード）、`kcopy<id>_*`（コピーしたウェアハウス） |
| CodeBuildのスタック、プロジェクト、ログ | `knoria-<id>-codebuild-deploy`、`knoria-<id>-codebuild-destroy` |
| デプロイバケット（リージョン内のインストールで共有） | `knoria-deploy-src-<account>-<region>`。キーは`<id>/`配下 |

関数、ロール、バケット、テーブル、ロググループは、CloudFormationがスタック名をもとに名前を付けるため、これらにもIDが含まれます。CDKブートストラップ（`CDKToolkit`）はリージョンごとに1つで、共有されます。

---

## デプロイの監視

### CloudShellから

`deploy.sh`は、ビルドID、CodeBuildコンソールのビルドへのリンク、そのログを追跡表示するコマンド（`aws logs tail /aws/codebuild/knoria-<id>-codebuild-deploy --follow --region <region>`）を出力します。その後、20秒ごとにビルドのステータスを読み取り、ビルドが新しいフェーズに入るたびに`02:15:31Z phase BUILD`のような行を出力します。

### CodeBuildコンソールから

ビルドの進行は、CodeBuildコンソールでも確認できます。アプリのリージョンのCodeBuildコンソールで、プロジェクト`knoria-<id>-codebuild-deploy`を開きます。このプロジェクトは、ビルドの終了時に`deploy.sh`がCodeBuildスタックを削除するまでの間だけ存在します。`PRE_BUILD`フェーズでは、ビルドがソースを取得して展開します。`BUILD`フェーズでは、デプロイを次の順序で実行します。ツールチェーンのインストール、モデルスモークチェック、Webアプリのビルド、CDKブートストラップ（存在しない場合）、ワーカーロールの作成（存在しない場合）、`cdk deploy --all`、最初のサインインユーザーの作成です。モデルスモークチェックは、アプリが送るのと同じリクエストを、架空の小さな入力を使ってこのアカウントのBedrockに送ります。失敗した場合は、スタックがデプロイされる前にビルドが停止します。`deploy.sh`は、ビルドのロググループ`/aws/codebuild/knoria-<id>-codebuild-deploy`の保持期間を30日に設定します。

<!-- screenshot: the CodeBuild console on the running build of knoria-<id>-codebuild-deploy, phase details tab -->

### セッションが終了したとき、または中断したとき

| イベント | 起こること | 対処 |
|---|---|---|
| CloudShellセッションが終了する（入力のない状態が20〜30分続いた後） | ビルドは実行を続け、最初のサインインユーザーも作成します。ただし、CodeBuildスタックを削除するスクリプトが終了しているため、このスタックだけが残ります | CloudShellをもう一度開いて`--follow`を付けて実行します。この実行が、ビルドの終了後に残ったスタックを削除します |
| Ctrl-Cで中断する | ビルドが停止し、CodeBuildスタックが削除されます。そのとき`cdk`がデプロイ中だったスタックは、そのまま単独で進み、完了するかロールバックします | そのスタックのデプロイまたはロールバックが終わるのを待ってから、`deploy.sh`をもう一度実行します |
| ビルドの実行中に`deploy.sh`をもう一度実行する | 二重に開始されるものはありません。スクリプトは停止し、`--follow`を付けて実行するよう案内します | `--follow`を付けて実行します |

```bash
cd sample-ontology-builder && bash deploy.sh --follow --region <region> --install-id <id>
```

### インストールの情報をもう一度表示する

`bash deploy.sh --info`は、デプロイ済みのインストールの情報をもう一度表示します。インストールID、リージョン、アプリのURL、ワーカーロールのARN、ユーザープールID、MCPのURLとクライアントID（またはリモートMCPがオフであること）を出力し、パスワードは出力しません。`--follow`と同様に、選択したリージョンのインストールを対象にするため、インストールがシェルのリージョンにない場合は`--region`でリージョンを指定します。

---

## デプロイ後

ビルドが成功すると、`deploy.sh`はCodeBuildスタックを削除し、サマリーを出力します。ここでは短縮して示します。完全なサマリーには、スタックと最初のサインインユーザーも表示されます。

```
  Knoria deployed (1a2b3c4d)
  Install: apne2
  Region:  ap-northeast-2 (the CloudFront web ACL in us-east-1)
  Worker:  arn:aws:iam::<account-id>:role/Knoria-apne2-Worker
           a customer account's role trusts this ARN, with the project's External ID
  App:     https://<distribution>.cloudfront.net
  Alarms:  confirm the SNS subscription mailed to you@example.com
  Again:   ./deploy.sh --info --region ap-northeast-2 --install-id apne2
```

1. サマリーの**App**の行にあるURLを開きます。
2. ユーザー名（既定ではメールアドレスの`@`より前の部分）またはメールアドレスと、招待に記載された一時パスワードでサインインします。
3. 求められたら、新しいパスワードを設定します。12文字以上で、英小文字、英大文字、数字、記号を含める必要があります。
4. SNSサブスクリプションのメールで、サブスクリプションを確認します。確認するまで、アラームのメールは配信されません。
5. 最初のデータソースを接続します。そのためには、データがあるアカウントのロールが、プロジェクトのExternal IDを条件に、サマリーの**Worker**の行にあるARNを信頼している必要があります。方法は[データソース](./sources.md)を参照してください。

<!-- screenshot: the hosted sign-in page asking for a new password at the first sign-in -->

:::caution
一時パスワードはすべてのインストールで同じです。招待が届いたら、すぐにサインインしてください。それまでは、アプリのアドレスとメールアドレスを知っている人が先にサインインできてしまいます。使われなかった一時パスワードは7日後に失効します。
:::

---

## インストールの更新

CloudShellで、クローンしておいた`sample-ontology-builder`ディレクトリの`main`ブランチを`git pull --ff-only origin main`で更新します。次のコマンドを実行し、既存のインストールと同じリージョンとインストールIDを選びます。

```bash
bash deploy.sh --source 'https://github.com/aws-samples/sample-ontology-builder.git#main'
```

スクリプトは、そのインストールがすでに存在することを伝え、更新するか、別のIDを選ぶか、中止するかを尋ねます。更新時の`--admin-email`は任意です。メールアドレスの質問で何も入力せずにEnterを押すと、インストールのサインインユーザーはそのまま残ります。初回デプロイと同じく、更新にも変更内容を確認するステップはありません。ビルドはデプロイ済みの内容とは何も比較せず（`cdk diff`なし）、`--require-approval never`で実行されます。そのため、人が使っているインストールを更新する前に、新しいコミットが何を変更するかを自分で確認してください。

---

## クリーンアップ

`destroy.sh`は、インストールを1つアカウントから削除します。インストール全体を削除することも、`--keep-data`でデータを残してアプリだけを削除することもできます。

```bash
bash destroy.sh                     # one whole install (type its ID to confirm)
bash destroy.sh --keep-data         # the app only
```

`destroy.sh`はリージョンを尋ね（インストールが見つかったリージョンがあらかじめ選択されています）、次に対象のインストールを決定します。リージョンにインストールが1つだけならそのインストール、複数あればメニューで選んだもの、または`--install-id`で指定したものです。インストールのスタックを一覧表示し、他のインストールには手を付けないことを示したうえで、インストールIDの入力を求めます。その後、CodeBuildプロジェクト（`knoria-<id>-codebuild-destroy`）が削除ビルドを実行します。これにソースzipは必要ありません。

| オプション | 意味 |
|---|---|
| `--keep-data` | アプリだけを削除します: `-App`、`-Ontop`、`-Edge`。`-Data`と`-Graph`のスタック、ユーザープール、Glueデータベース、ワーカーロールは残ります |
| `--purge-deploy-bucket` | デプロイバケット内のこのインストールのファイルも削除します。他のインストールのファイルが残っていなければ、バケットも削除します |
| `--region`、`--install-id`、`--yes`、`--preflight`、`--help` | `deploy.sh`と同じです。ここでの`--preflight`は、モデル呼び出しを除いたチェックを実行します |

ビルドは次の順序で削除します。スタックを削除するのは、そのタグがこのインストールとこのリージョンを示している場合だけです。

| 順序 | 削除されるもの |
|---|---|
| 1 | `Knoria-<id>-App`、次に`Knoria-<id>-Ontop`、アプリスタックがなくなった後に`us-east-1`の`Knoria-<id>-Edge` |
| 2 | Neptuneクラスター（削除保護をオフ、最終スナップショットなし）、次に`Knoria-<id>-Graph` |
| 3 | `Knoria-<id>-Data`、次にそのスタックが保持していたもの: DynamoDBテーブル、すべてのS3バケット（全バージョンを含む）、S3ベクトルバケットとそのインデックス、S3 Expressディレクトリバケット |
| 4 | すべてのサインインユーザーを含むCognitoユーザープール（先にそのドメイン） |
| 5 | Glueデータベース`knoria<id>_*`と`kcopy<id>_*` |
| 6 | インストールの名前プレフィックスを持つロググループ |
| 7 | ワーカーロール。CloudShellデプロイがこのインストールとリージョンのために作成したことをタグが示している場合のみ |

`--keep-data`を指定すると、ステップ2〜5とワーカーロールは省略されます。スクリプトは、`CDKToolkit`とそのアセット、別のインストール、アカウント内のその他のものには一切触れません。`--purge-deploy-bucket`を渡さない限り、デプロイバケットは残ります。次の2つは、スクリプトに削除のステップがないため、アカウントにそのまま残ります。Dataスタックが保持するKMSキーと、インストール自身のアカウント内のデータベース接続が実行時に作成したもの（`knoria-<id>-conn-*`）です。削除できなかったものがあると、ビルドはその名前を示して失敗します。`destroy.sh`をもう一度実行してください。すでになくなっているものは省略されます。

:::danger
インストールの削除は元に戻せません。そのインストールのすべてのプロジェクト、文書、アップロードしたファイル、コピーしたウェアハウス、ナレッジグラフ、サインインユーザーが削除され、バックアップは残りません。削除してから同じ名前で作り直したワーカーロールは、もはや顧客ロールが信頼するロールではありません。顧客ロールの信頼ポリシーにはワーカーロールの名前を書きますが、IAMが保持するのは名前ではなく、そのロールの一意のIDです。そのため、顧客アカウントとの接続は切れます。
:::

---

## トラブルシューティング

| 症状 | 原因 | 対処 |
|---|---|---|
| `Cannot have more than 0 builds in queue` | 新しいアカウントのCodeBuildクォータ（事前チェックの注記が報告しているとおり） | `L-596BEAB4`の引き上げをリクエストするか、AWS Supportに問い合わせます |
| 事前チェックまたはモデルスモークチェックでの`Model use case details have not been submitted`または`AccessDeniedException` | Anthropicのユースケースフォーム（新しいアカウントが一度だけ送信します） | Bedrockコンソールで送信して数分待ちます |
| `Specified ReservedConcurrentExecutions ... decreases account's UnreservedConcurrentExecution below its minimum value` | Lambdaの同時実行数の上限が200未満です | `L-B99A9384`の引き上げをリクエストします |
| Athenaワークグループ`knoria-<id>`またはCognitoドメイン`knoria-login-<id>-<account>`がすでに存在する | 同じIDの以前のインストールが、スタックのない状態でそれを残しました | 先に`destroy.sh --install-id <id>`を実行します。これにより、そのドメインを持つユーザープールが削除されます。ワークグループ用のステップはないため、残ったワークグループは自分で削除します |
| `install ID <id> is the install in <region>'s` | そのIDのワーカーロールとエッジスタックが、別のリージョンのインストールに属しています | 別のIDを選びます |
| イメージのプル時の`toomanyrequests` | ベースイメージはパブリックECRと`ghcr.io`から取得され、CodeBuildの共有アドレスが匿名アクセスの上限に達しました | 少し時間をおいて、もう一度デプロイします |
| `Your account must be verified before you can add new CloudFront resources` | 新しいアカウントに対するCloudFrontの検証 | AWS Supportに問い合わせてから、もう一度デプロイします。すでに存在するスタックは更新されるだけです |
| `requires bootstrap stack version` | アカウントの既存のCDKブートストラップが古くなっています。ビルドが既存のブートストラップを変更することはありません | アカウント管理者が`cdk bootstrap`を実行します |
| NeptuneまたはVPC関数の削除に時間がかかる | それらのネットワークインターフェイスの解放に、20〜40分かかることがあります（見積もり） | 待ちます。削除ビルドは180分でタイムアウトします |

ビルドが失敗すると、`deploy.sh`はログの末尾と、ログ全体を読むコマンド`aws logs tail /aws/codebuild/knoria-<id>-codebuild-deploy --since 4h --region <region>`を出力します。

---

## デプロイアーキテクチャ

次の図は、`deploy.sh`を1回実行したときに起こることを順に示します。

```
deploy.sh (CloudShell)
  ├─ GitHubからデプロイするソースを取得
  ├─ source.zipとsettings.envをアップロード
  │   → s3://knoria-deploy-src-<account>-<region>/<id>/deploy/<timestamp>/
  ├─ スタックknoria-<id>-codebuild-deployを作成
  ├─ ビルドを開始し、フェーズを追跡
  │   ↓
  │  CodeBuild (ARM、BUILD_GENERAL1_LARGE、特権モード、タイムアウト180分)
  │   ├─ PRE_BUILD: ソースを取得して展開
  │   └─ BUILD: デプロイを実行
  │       ├─ ツールチェーン、設定、モデルスモークチェック、Webビルド
  │       ├─ cdk bootstrap (アプリのリージョンとus-east-1、存在しない場合)
  │       ├─ ワーカーロールKnoria-<id>-Worker (存在しない場合)
  │       ├─ cdk deploy --all
  │       │   ├─ Knoria-<id>-Edge    (us-east-1)
  │       │   ├─ Knoria-<id>-Data
  │       │   ├─ Knoria-<id>-Graph
  │       │   ├─ Knoria-<id>-Ontop   (オプション)
  │       │   └─ Knoria-<id>-App
  │       └─ 最初のサインインユーザー → Cognitoの招待メール
  └─ CodeBuildスタックを削除し、サマリーを出力
```
