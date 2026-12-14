---
title: "必要な権限"
description: "CloudShellからKnoriaをデプロイするためのIAM権限とサービスクォータ、およびスタックが作成するロール"
---

## 概要

このページでは、Knoriaのデプロイに必要なAWSの権限をまとめます。デプロイには3つのプリンシパル（権限を与えられてAWSの操作を行う人やロール）が順に関わります。スクリプトを実行する人、ビルドが使うCodeBuildロール、CDKブートストラップロールです。以下では、それぞれに何が許可されるか、事前チェック（デプロイの前にアカウントを確認するスクリプト）がその権限をどう確認するか、デプロイ後に製品が動作するためにスタックがどのロールを作成するか、あらかじめどのサービスクォータをリクエストするかを順に説明します。手順は[クイックデプロイガイド](./deployment.md)にあります。プロジェクト内の人のロール（オーナー、編集者、閲覧のみ）はIAM権限ではありません。[セキュリティ](./security.md)を参照してください。

```
スクリプトを実行する人    → CloudFormation →   CodeBuildロール         → cdk deploy →   CDKブートストラップロール
deploy-user-policy.json                        codebuild-policy.json                    cdk-hnb659fds-*
```

| プリンシパル | ポリシー | 行うこと |
|---|---|---|
| `deploy.sh`、`destroy.sh`、`preflight.sh`を実行する人 | `docs/deployment/iam/deploy-user-policy.json`、または管理者アクセス権 | ソースをアップロードし、CodeBuildスタックを作成し、ビルドを開始して追跡し、事前チェックを実行します |
| CodeBuildロール（ビルドが使うIAMロール） | `docs/deployment/iam/codebuild-policy.json`。同じ内容が、CodeBuildスタックのテンプレート`deploy-codebuild.yml`と`destroy-codebuild.yml`にインラインポリシーとして記述されています | デプロイビルドでは、CDKブートストラップとワーカーロールの作成（それぞれ存在しない場合のみ）、モデルスモークチェック、`cdk deploy --all`、最初のサインインユーザーの作成を行います。削除ビルドでは、スタックと、スタックが保持するものを削除します |
| CDKブートストラップロール（`cdk-hnb659fds-*`） | `cdk bootstrap`が作成します | `cdk deploy`がデプロイロールを引き受け、CloudFormationが実行ロールとしてリソースを作成します |

:::caution
スクリプトを実行する人のポリシーは範囲が狭く見えますが、保持者はCodeBuildロールを作成し、そのロールとしてビルドを実行できます。このポリシーを持つ人は、`codebuild-policy.json`が及ぶ範囲までアカウントを変更でき、さらにその先まで変更できます。このポリシーは、`knoria-*-codebuild-*`という名前のロールにどのインラインポリシーを与えるかを制限していないためです。このことを踏まえて付与してください。
:::

---

## スクリプトを実行する人

スクリプトを実行する人には、次の表のポリシーが必要です。`<ACCOUNT_ID>`を対象アカウントのIDに置き換えたうえで、`docs/deployment/iam/deploy-user-policy.json`を、CloudShellを開くIAMユーザーまたはロールにアタッチします。表の各行は、このポリシーのステートメントです。リソースは、最後の3つのステートメントを除き、Knoriaが使う名前に絞られています。

| ステートメント | アクション | リソース | 用途 |
|---|---|---|---|
| `CodeBuildStacks` | CloudFormation: スタックの作成、更新、削除、参照、変更セット | スタック`knoria-*-codebuild-*` | デプロイまたは削除のCodeBuildスタック |
| `ReadKnoriaStacks` | `cloudformation:DescribeStacks`、`cloudformation:ListStackResources` | スタック`Knoria-*` | インストールの状態と出力の読み取り |
| `CodeBuildProjects` | CodeBuild: プロジェクトの作成、更新、削除、読み取り、ビルドの開始、停止、読み取り | プロジェクト`knoria-*-codebuild-*` | ビルドの開始と追跡 |
| `CodeBuildRoles`、`PassCodeBuildRoles` | IAM: ロールの作成、タグ付け、読み取り、削除、インラインポリシーの設定と削除、`codebuild.amazonaws.com`に限った`iam:PassRole` | ロール`knoria-*-codebuild-*` | スタックが作成するCodeBuildロール |
| `DeployBucket` | S3: バケットの作成と削除、パブリックアクセスのブロック、オブジェクトとバージョンの一覧取得、書き込み、取得、削除 | `knoria-deploy-src-<ACCOUNT_ID>-*` | ソースzip、設定ファイル、削除用スクリプト |
| `BuildLogs` | Logs: イベントとストリームの読み取り、保持期間の設定、ロググループの削除 | `/aws/codebuild/knoria-*-codebuild-*` | 失敗したビルドのログの表示、ログの保持期間を30日に設定 |
| `InitialUser` | `cognito-idp:AdminGetUser`、`cognito-idp:AdminCreateUser` | アカウントのユーザープール | 最初のサインインユーザー。現在はビルドが作成しますが、事前チェックは今も、実行者についてこの2つのアクションを確認します |
| `PreflightReads` | `iam:SimulatePrincipalPolicy`、`iam:GetRole`、Service Quotasの読み取り、`lambda:GetAccountSettings`、`bedrock:GetInferenceProfile`、SSMパラメーターの読み取り、`ec2:DescribeRegions`、`rds:DescribeOrderableDBInstanceOptions`、`athena:GetWorkGroup`、`cognito-idp:DescribeUserPoolDomain`、`logs:DescribeLogGroups` | `*` | 事前チェックの読み取り専用チェック |
| `PreflightModelCalls` | `bedrock:InvokeModel` | Claudeモデルと推論プロファイル、Nova埋め込みモデル | 事前チェックの4回のモデル呼び出し |

:::note
事前チェックが実行者についてシミュレートするアクションは、すべてこのポリシーに含まれています。スクリプトは、ポリシーファイルに記載のない呼び出しも行います。

- リージョン内のインストールを見つけるための、スタック名なしの`cloudformation describe-stacks`。ポリシーが許可しているのは、Knoriaのスタック名に対する`DescribeStacks`だけです。
- インストールIDが属するリージョンを見つけるための、ワーカーロールに対する`iam list-role-tags`。拒否された場合、スクリプトは代わりにインストールのエッジスタックのタグを読み取ります。
- デプロイ済みインストールの検索バックエンドを読み取るための`cloudformation describe-stack-resources`（`deploy.sh`）。拒否された場合は、`s3vectors`があらかじめ選択されます。
- 検索バックエンドが`lancedb`の場合: `ec2 describe-availability-zones`と、プローブ用ディレクトリバケットの作成と削除。
- デプロイバケットにないS3の`--source`の読み取り。

スクリプトがこれらのいずれかで停止した場合は、その呼び出しを許可するか、管理者アクセス権でスクリプトを実行してください。
:::

---

## CodeBuildロール

CodeBuildロールは、デプロイビルドと削除ビルドがAWSの操作を行うときに使うIAMロールです。このロールはCodeBuildスタック（`deploy.sh`と`destroy.sh`がビルドのために作成するCloudFormationスタック）が作成し、スタックとともに削除されます。どちらのスクリプトも、ビルドが終わるとそれぞれのCodeBuildスタックを削除するためです。このロールのインラインポリシーには、次のステートメントがあります。

| ステートメント | アクション | 用途 |
|---|---|---|
| `CloudFormationAndBootstrap` | `cloudformation:*`、SSMパラメーター（読み取り、書き込み、削除、タグ付け）、`tag:GetResources` | スタック、ブートストラップのバージョン、エッジスタックからのクロスリージョン参照、削除されたスタックが残したものの検出 |
| `AssumeCdkBootstrapRoles` | ロール`cdk-hnb659fds-*`に対する`sts:AssumeRole` | `cdk deploy` |
| `ComputeAndStorage` | `lambda:*`、`s3:*`、`s3vectors:*`、`s3express:*`、`aoss:*`、`dynamodb:*`、`sqs:*`、`sns:*`、`states:*`、`events:*`、`logs:*`、`cloudwatch:*`、`secretsmanager:*`、`athena:*`、`glue:*`、`ecs:*`、`servicediscovery:*`、`route53:*` | 関数、キュー、トピック、ステートマシン、ルール、ログ、アラーム。バケットとテーブル。各バックエンドの検索インデックス。AthenaワークグループとGlueデータベース。OntopのサービスとプライベートDNS |
| `Encryption` | KMS: キーの参照、エイリアスの一覧取得、グラントの作成、暗号化、復号、データキーの生成 | キーの使用。このステートメントには、キーを作成または削除するアクションは含まれません |
| `ContainerImages` | `ecr:*`、`ecr-public:GetAuthorizationToken`、`sts:GetServiceBearerToken` | ビルドしたイメージのプッシュ、パブリックなベースイメージのプル |
| `GraphNetwork` | `ec2:Describe*`と、VPC、サブネット、ルート、セキュリティグループ、ネットワークインターフェイス、VPCエンドポイント、タグの作成、変更、削除 | グラフとOntopの分離されたVPC |
| `Graph` | `rds:*`、`neptune-db:*` | Neptune Serverlessクラスター |
| `Models` | Claudeモデルと推論プロファイル、およびNova埋め込みモデルに対する`bedrock:InvokeModel`、`bedrock:InvokeModelWithResponseStream`、`bedrock:GetInferenceProfile`、`bedrock:GetFoundationModel` | モデルスモークチェック |
| `AgentRuntimes` | `bedrock-agentcore:*` | steward、evaluator、answererの各ランタイム |
| `WebAndSignIn` | `cloudfront:*`、`wafv2:*`、`apigateway:*`、`execute-api:*`、`cognito-idp:*` | Webディストリビューション、Web ACL、HTTP API、ユーザープール、最初のサインインユーザー |
| `KnoriaAndBootstrapRoles` | ロール`cdk-hnb659fds-*`と`Knoria-*`に対するIAMロールのアクション（作成、削除、タグ付け、更新、ポリシーのアタッチとデタッチ、インラインポリシーの設定と削除、`iam:PassRole`） | ワーカーロール、スタックのロール、ブートストラップロール |
| `ServiceLinkedRoles` | `aws-service-role/*`に対する`iam:CreateServiceLinkedRole`、`iam:GetRole` | サービスにリンクされたロール |

このロールの権限が広いのは、1つのビルドがCDKをブートストラップし、ワーカーロールを作成し、モデルを呼び出し、すべてのスタックをデプロイし、削除時にはスタックとスタックが保持するものを削除するためです。ポリシーは、AWS管理ポリシーの`PowerUserAccess`を使う代わりに、Knoriaのスタックが持つサービスを列挙し、IAMについてはブートストラップロール、`Knoria-*`という名前のロール、サービスにリンクされたロールだけを対象にしています。

ビルドは、アプリのリージョンと`us-east-1`のうちブートストラップが存在しないところでだけ、CDKの既定の設定で`cdk bootstrap`を実行し、既存のブートストラップはそのままにします。既定のブートストラップのCloudFormation実行ロール（`cdk-hnb659fds-cfn-exec-role-*`）は、`AdministratorAccess`を持ちます。別の実行ポリシーが必要なアカウントでは、デプロイの前に両方のリージョンをブートストラップしておきます。

---

## 事前チェックが権限を確認する方法

```bash
bash deploy.sh --preflight
```

事前チェックは、スクリプトを実行する人に必要な権限があるかを、実際には何も作成せずに確認します。`preflight.sh`のセクション1は、`deploy.sh`と`destroy.sh`が自ら行う呼び出しが許可されるかどうかを、`iam:SimulatePrincipalPolicy`でIAMに問い合わせます（シミュレーション）。引き受けたロールのセッションは、そのロールとしてシミュレートされます。

| シミュレート対象のリソース | アクション |
|---|---|
| CodeBuildスタック`knoria-<id>-codebuild-deploy` | `cloudformation:CreateChangeSet`、`ExecuteChangeSet`、`DescribeStacks`、`DeleteStack` |
| CodeBuildプロジェクト | `codebuild:CreateProject`、`StartBuild`、`BatchGetBuilds`、`StopBuild` |
| CodeBuildロール | `iam:CreateRole`、`PutRolePolicy`、`DeleteRolePolicy`、`DeleteRole`、および`codebuild.amazonaws.com`への`iam:PassRole` |
| デプロイバケットと、その中のソースオブジェクト | `s3:CreateBucket`、`PutBucketPublicAccessBlock`、`ListBucket`、`PutObject` |
| ビルドのロググループ | `logs:FilterLogEvents`、`PutRetentionPolicy`、`DeleteLogGroup` |
| リージョンのユーザープール | `cognito-idp:AdminCreateUser`、`AdminGetUser` |

```
1. The caller's own permissions (deploy.sh, destroy.sh)
  [ok]   cloudformation:CreateChangeSet
  [FAIL] codebuild:StartBuild (implicitDeny)
```

- **`iam:SimulatePrincipalPolicy`がない場合**、事前チェックはエラーとともに`[info] could not simulate (needs iam:SimulatePrincipalPolicy)`を出力し、これがデプロイの失敗を意味するわけではないと付け加え、シミュレーションの残りを省略して他のチェックを実行します。
- **セクション2、組織ポリシー**。CodeBuildロールが使用するアクションのうち34個（サービスごとに1〜3個）について同じシミュレーションを実行し、組織ポリシー（AWS OrganizationsのSCP）がそれぞれを許可するかどうかだけを読み取ります。そのため、スクリプトを実行する人がこれらのアクションの権限を持っている必要はありません。組織ポリシーが拒否したアクションは、`[FAIL] <action> denied by an organization policy`として報告されます。シミュレーションを実行できない場合、このセクションは省略されます。
- **シミュレーションの限界**。チェックが失敗した場合、事前チェックは最後に、拒否がアクセス許可の境界や組織ポリシーに由来する可能性もあることを伝えます。Bedrockへのアクセスとクォータは、シミュレーションではなく実際の呼び出しで確認されます。

事前チェックは、すべてのチェックに合格すると0、1つでも失敗すると2、実行できなかった場合は1で終了します。

---

## スタックが作成するロール

以下は、デプロイ後に製品が動作するときに使うIAMロールで、スタックが定義します。API、ワーカー、グラフ関数は、それぞれ別のロールで動作します。

| ロール | 使用するもの | 許可されること |
|---|---|---|
| `Knoria-<id>-Worker`（ワーカーロールで、存在しない場合にビルドが作成し、アプリスタックが名前でインポートします） | ワーカー関数: 分析、質問、評価 | データソースを読み取ります。別のアカウントのロールを引き受けられるのは、`text2sql-`で始まるセッション名を使う場合だけです。顧客アカウント（データがあるアカウント）のロールがこのロールを信頼します |
| データ範囲付きの読み取りロール（`CsvScopedReader`、`CopyScopedReader`） | ワーカーロールのみ。セッションは最長1時間です | データ範囲が制限された1人のメンバーのテーブルを指定するセッションポリシーのもとで、インストールにアップロードまたはコピーされたデータをAthena経由で読み取り、クエリ結果を書き込みます |
| API関数のロール | `/api/*`の背後にあるAPI | `sts:AssumeRole`はなく、グラフへの直接アクセスもありません。ワーカー、ステートマシン、グラフローダーを起動します。これらはそれぞれ独自のロールで動作します |
| グラフローダーのロール | グラフローダー関数 | グラフへの唯一の書き込み元です |
| グラフリーダーのロール | グラフリーダー関数 | グラフを読み取るだけで、それ以外は何もしません |
| OCR関数のロール | OCR関数 | ページ画像がある文書バケットを読み取るだけで、それ以外は何もしません |
| リモートMCPエンドポイントのロール | `/api/mcp` | Glue、Step Functions、Claudeモデルの呼び出し、顧客ロールの引き受け、文書オブジェクトとナレッジオブジェクトへの書き込みはできません |
| `Knoria-<id>-App-McpAuth-<region>` | MCP認可関数 | MCPトークン署名キー（KMSキー）が署名を許可する唯一のプリンシパルです |
| 検索サービスのロール（LanceDBのみ） | 検索サービス関数 | ディレクトリバケットのセッションとコミットロックの項目だけで、それ以外はありません |
| マネージドJDBC接続のロール | 実行時に作成される、インストール自身のアカウント内のデータベース接続 | それぞれにアクセス許可の境界`knoria-<id>-conn-boundary`が付きます（ロールの権限はこの境界を超えられません） |

3つのAgentCoreランタイム、リアルタイム通知の関数、その他のMCP認可関数にも、それぞれ独自のロールがあります。これらのロールのうち、削除せずにそのまま維持する必要があるのは、ワーカーロールだけです。削除してから同じ名前で作り直したワーカーロールは、もはや顧客ロールが信頼するロールではありません。IAMが、信頼するロールの一意のIDを保持するためです。

---

## リクエストするサービスクォータ

デプロイには、アカウントの次の3つのクォータが必要な値以上である必要があります。足りない場合は、デプロイの前に引き上げをリクエストします。

| クォータ | サービス | コード | 必要な値 |
|---|---|---|---|
| Concurrently running builds for ARM/Large environment | CodeBuild | `L-596BEAB4` | 1以上（デプロイビルド用） |
| Concurrently running builds for ARM/Small environment | CodeBuild | `L-5ED1D25B` | 1以上（削除ビルド用） |
| Concurrent executions | Lambda | `L-B99A9384` | 200以上: スタックは現在100を予約し、Lambdaは100を予約なしのまま確保します |

事前チェックは、2つのCodeBuildクォータについては適用済みの値を、適用済みの値がなければ既定値を読み取り、Lambdaの上限はアカウントのLambda設定から読み取ります。予約済みの同時実行数はスタックが宣言する値を数えるため、Lambdaの数値はリリースによって変わることがあります。Amazon Bedrockのモデルアクセスはクォータではありません。[Bedrockモデルアクセス](./deployment.md#bedrockモデルアクセス)を参照してください。

---

## 顧客が付与するもの

Knoriaがインストールされたアカウントとは別のAWSアカウント（顧客アカウント）にあるデータソースは、データの所有者がそのアカウントに作成するロール（顧客ロール）を通じて読み取られます。顧客ロールは、次の条件を満たす必要があります。

- 顧客ロールは、インストールのワーカーロール`arn:aws:iam::<account-id>:role/Knoria-<id>-Worker`を信頼します。このARNは`deploy.sh --info`で出力されます。
- 信頼ポリシーは、プロジェクトのExternal IDを条件として必須にします。Knoriaは、信頼ポリシーがExternal IDを確認しないロールを拒否します。
- Knoriaは、`text2sql-`で始まるセッション名で顧客ロールを引き受けます。

顧客ロールがデータに対して許可しなければならない内容は、[データソース](./sources.md)で説明しています。2つのアカウントを分離する方法は、[セキュリティ](./security.md)で説明しています。
