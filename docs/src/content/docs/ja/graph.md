---
title: "ナレッジグラフ"
description: "プロジェクトのオントロジーをグラフとして書いたもの: グラフに何が入るか、ナレッジバージョンと文書がどのようにグラフに入るか、何がグラフを読むか"
---

## 概要

Knoriaは、データベース、文書、概念の定義という3種類のソースから、プロジェクトのデータのオントロジーを構築します。製品では、これをプロジェクトのナレッジと呼びます。ナレッジグラフは、そのオントロジーをグラフとして書いたものです。業務概念とその間の関係が、データのテーブル、列、コード一覧、用語、指標に結び付けられています。分析された文書ごとに、グラフが1つ加わります。このグラフには、文書で見つかったエンティティとステートメントが引用文とともに入り、オントロジーの項目にリンクされます。

Knoriaは、ナレッジバージョンを公開するときと文書を分析するときにグラフを書き込み、Amazon Neptuneに保持します。このグラフは派生ビューです。グラフ内のすべての名前付きグラフは、公開の際にS3へ書き込まれたファイルから再構築できます。信頼できる情報源は、[ナレッジモデルとバージョン](./knowledge.md)で説明しているナレッジスナップショットのままです。SQLは常にそのスナップショットからコンパイルされ、グラフからコンパイルされることはありません。

| グラフにあるもの | グラフにないもの |
|--------------|------------------|
| 公開された各ナレッジバージョンのオントロジー: 概念とその関係、テーブル、列、コード一覧、用語、指標 | ウェアハウスの行。ソーステーブルの行がNeptuneにコピーされることはありません |
| 公開された各バージョンのR2RMLマッピング: 行がどのようにトリプル（主語、述語、目的語からなる、グラフの基本単位）になるか | 候補のナレッジバージョンと破棄済みのナレッジバージョン |
| 分析された文書バージョンごとに1つのグラフ: エンティティ、引用文付きのステートメント、ナレッジ項目へのリンク | 文書ファイルとその全文 |

マッピンググラフが保持するのは`urn:knoria:{project_id}:row/{table}/{key}`のようなテンプレートであり、行そのものは保持しません。インスタンスIRI（1人の顧客のように、データ内の特定の1つの対象を指す識別子）がノードとして現れるのは、そのIRIに解決されるキー値、コード、または用語の値を文書が挙げている場合だけです。

回答時に読まれるのは文書グラフだけで、読むものは2つあります。回答の裏付けとなる文書の根拠と、質問のために選択されたテーブルについて文書が述べているルールです。この読み取りを行うLambda関数であるグラフリーダーは、ステートメントクエリで読む文書グラフを名前で指定します。リンククエリが照合するのは`kn:linkedTo`トリプルであり、このトリプルを保持するのは文書グラフだけです。バージョンのオントロジーグラフとマッピンググラフは、文書グラフと並べてロードされます（文書のリンクは、オントロジーグラフが定義するIRIを指します）。しかし、製品のどの部分も、それらのトリプルを読み戻しません。グラフをNeptuneに書き込むLambda関数であるグラフローダーも、Neptuneに問い合わせるのは、どの名前付きグラフが存在するかだけです。問い合わせるのは、モジュール（バージョンのグラフを分割した部品）をロードするときと、プロジェクトのグラフを削除または数えるときです。

```
v{NNNN}を公開                            文書を分析（v{NNNN}）
  ├─ ontology.ttl, mapping.ttl             └─ analysis/v{NNNN}.ttl
  └─ graph-modules.json                          ↓
        ↓                                        ↓
グラフローダーLambda（グラフVPC内、唯一の書き込み元）
        ↓
Neptuneの名前付きグラフ
        ↓
グラフリーダーLambda（読み取り専用ロール） → 質問に対する文書の根拠と文書のルール
```

---

## 名前付きグラフとIRI

ナレッジグラフは1つの大きなグラフではなく、名前の付いた複数のグラフ（名前付きグラフ）の集まりです。公開された各バージョンのオントロジーとマッピング、および文書の各分析バージョンが、それぞれ自分のグラフを持つため、グラフ1つを名前で指定して読み取り、置き換え、削除できます。すべてのグラフ名は、プロジェクトの名前空間である`urn:knoria:{project_id}:`で始まります。各グラフ名は、グラフが書き込まれる前にDynamoDBにも登録されます（`PK PROJECT#{project_id}`、`SK NAMED_GRAPH#{name}`）。そのため、プロジェクトや文書を削除するときに、そのグラフを名前で削除できます。

| 名前付きグラフ | 内容 |
|-------------|---------|
| `urn:knoria:{project_id}:graph/ontology/v{NNNN}` | 公開された1つのナレッジバージョンのオントロジー |
| `urn:knoria:{project_id}:graph/mapping/v{NNNN}` | 同じバージョンのR2RMLマッピング |
| `urn:knoria:{project_id}:graph/module/{kind}/{digest}` | バージョングラフの組み立て元になる、コンテンツアドレス方式のモジュール1つ（`kind`は`ontology`または`mapping`） |
| `urn:knoria:{project_id}:graph/document/{document_id}/v{NNNN}` | 1つの文書の1つの分析バージョン |

バージョンをロードしても、他のバージョンのグラフが削除されることはありません。グラフ内の各項目はIRI（その項目を指す識別子）を持ち、その形式は次のとおりです。

| 項目 | `urn:knoria:{project_id}:`配下のIRI |
|------|--------------------------------------|
| テーブル、列 | `table/{table}`、`column/{table}/{column}` |
| 結合 | `join/{join_id}` |
| 概念、関係の種類、概念間の関係 | `concept/{name}`、`relation-type/{name}`、`relation/{id}` |
| 用語、指標 | `term/{term}`、`metric/{metric_id}` |
| コード一覧、コード | `codes/{domain}`、`codes/{domain}/{code}` |
| 概念インスタンス（キー値を埋め込むテンプレート） | `entity/{concept}/{key}` |
| 行（同じ種類のテンプレート、マッピンググラフのみ） | `row/{table}/{key}` |
| 文書、ステートメント、セグメント | `document/{document_id}`、`document/{document_id}/statement/{id}`、`document/{document_id}/segment/{index}` |

IDから作られるIRIのパスセグメントでは、ドットは`__`になり、ASCIIの英字、数字、`-`、`_`、`~`以外の文字はパーセントエンコードされます。そのため、テーブル`sakila.rental`は`table/sakila__rental`になります。`scoped-v1`識別子形式（各テーブルに不透明なIDを与える形式）のスナップショットでは、これらのセグメントは代わりに`v1/`に続くUTF-8バイト列の16進表記として書かれ、概念インスタンスは`entity-v1/{scope}/{concept}/{key}`として書かれます。2つの名前が同じIRIにエンコードされるスナップショットは、公開が拒否されます（`knowledge.rdf_identifier_collision`）。

---

## 語彙

グラフはRDFで書かれます。RDFは、1つ1つの事実をトリプルとして記述するW3C標準です。語彙は、そのトリプルで使うクラス名とプロパティ名の集まりです。Knoriaは、標準の語彙で書けるものには標準の語彙を使い、標準が定めていないものにだけ独自の語彙（表の最後の行）を使います。

| 語彙 | 用途 |
|------------|----------|
| RDF、RDFS | テーブルのクラス（`rdfs:Class`）、列のプロパティ（`rdf:Property`）、ラベルとコメント |
| OWL | `owl:Class`としての概念、`rdfs:domain`と`rdfs:range`を持つ`owl:ObjectProperty`としての関係 |
| SKOS | 各言語のラベル（`skos:prefLabel`、`skos:altLabel`）、定義、`skos:broader`、`skos:ConceptScheme`としてのコード一覧、`skos:exactMatch`および`skos:broadMatch`としての採用済みの文書リンク |
| R2RML | マッピンググラフ全体 |
| PROV | 文書の`prov:generatedAtTime` |
| SHACL | 名前空間`urn:knoria:shapes#`にある品質シェイプ |
| `kn:`（`urn:knoria:vocab#`） | 標準が定めていないもの: `kn:tableRole`、`kn:grain`、`kn:columnRole`、`kn:aggregation`、`kn:filter`、`kn:timeColumn`、`kn:appearsIn`、`kn:viaJoin`、`kn:coverage`、および文書向けの語彙である`kn:Statement`、`kn:evidence`、`kn:quote`、`kn:linkedTo` |

### オントロジーグラフ

オントロジーグラフは、1つのナレッジバージョンが保持する概念とその関係、テーブル、列、コード一覧、用語、指標を記述したグラフです。すべてのテキストには言語タグが付きます。基本言語の言葉（ナレッジの基本言語で書かれた言葉）にはその言語のタグが、翻訳された各表現にはその言語のタグが付きます。以下は、簡略化した説明用の抜粋です。

```turtle
@prefix kn:   <urn:knoria:vocab#> .
@prefix owl:  <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .

<urn:knoria:PROJECT_ID:concept/customer> a owl:Class, skos:Concept ;
    skos:prefLabel "Customer"@en, "고객"@ko ;
    kn:identifiedBy <urn:knoria:PROJECT_ID:column/sakila__customer/customer_id> .

<urn:knoria:PROJECT_ID:table/sakila__rental> a rdfs:Class ;
    rdfs:label "Rentals"@en ;
    kn:tableRole "event" ;
    kn:physicalTable "sakila.rental" .

<urn:knoria:PROJECT_ID:metric/sakila__rental__rental_count> a kn:Metric, skos:Concept ;
    skos:prefLabel "Rentals"@en ;
    kn:onTable <urn:knoria:PROJECT_ID:table/sakila__rental> ;
    kn:aggregation "count" ;
    kn:timeColumn <urn:knoria:PROJECT_ID:column/sakila__rental/rental_date> ;
    kn:status "valid" .
```

上位の概念の一種である概念は、`rdfs:subClassOf`と`skos:broader`の両方を持ちます。用語は`skos:Concept`かつ`kn:Term`であり、`kn:refersTo`でそのテーブルと列を指します。

### マッピンググラフ

マッピンググラフは、テーブルの行をトリプルとして読むためのルールを記述したグラフです。テーブルはクラスになり、列と結合はプロパティになります。ルールは、リレーショナルデータをRDFにマッピングするW3C標準の言語であるR2RMLだけで書かれています。そのため、オントロジーに対するクエリをSQLに変換するOBDA（オントロジーに基づくデータアクセス）エンジンは、このグラフをそのまま読めます。この製品では、後述するOntopがそのエンジンです。テーブルがクラスとしてマッピングされるのは、行キーが一意であると数えて確認できた場合（`key_verified`）だけです。R2RMLは集合セマンティクスで読まれ、同じIRIを共有する2つの行は1つになるためです。そのようなキーを持たない親テーブルにも、親のキーが一意であると測定した結合を通じて到達できます。この場合、親テーブルはクラスとしてではなく、その結合のターゲットとして到達されます。マッピングされた各テーブルは、テーブルそのものではなく行ビューを読みます。行ビューは、テーブルから除外ルール（テストユーザーの行のように、すべての数値から除く行を定めるルール）が除外する行を除いたもので、ナレッジバージョンにちなんだ名前のスキーマに置かれます。以下の説明用の抜粋では、各列に1つずつ付く`rr:predicateObjectMap`を省略しています。

```turtle
@prefix rr: <http://www.w3.org/ns/r2rml#> .

<urn:knoria:PROJECT_ID:map/sakila__rental> a rr:TriplesMap ;
    rr:logicalTable [ rr:tableName "\"knoria_rows_v0012\".\"sakila__rental\"" ] ;
    rr:subjectMap [
        rr:template "urn:knoria:PROJECT_ID:row/sakila__rental/{knoria_key_0}" ;
        rr:class <urn:knoria:PROJECT_ID:table/sakila__rental> ] ;
    rr:predicateObjectMap [
        rr:predicate <urn:knoria:PROJECT_ID:join/sakila__rental-%3Esakila__customer%3Acustomer_id> ;
        rr:objectMap [
            rr:parentTriplesMap <urn:knoria:PROJECT_ID:map/sakila__customer> ;
            rr:joinCondition [ rr:child "\"customer_id\"" ; rr:parent "\"customer_id\"" ] ] ] .
```

行ビュー（`knoria_rows_v{NNNN}`配下のリレーション）は、Ontopに対してのみ宣言されます。ウェアハウスには作成されません。SQLが実行される前に、各行ビューは、そのテーブルで残る行を選択するクエリに置き換えられます。

---

## グラフモジュールとローダー

公開では、オントロジーグラフとマッピンググラフをそれぞれ、モジュールと呼ぶ部品に分割します。内容が変わらなかったモジュールは次のバージョンでも同じモジュールなので、新しいバージョンは変更された部分だけをロードします。

| ステップ | 詳細 |
|------|--------|
| 分割 | 名前付きの主語と、そこからぶら下がる空白ノードは、1つのコンポーネントとしてまとめられます |
| バケット分け | コンポーネントは、主語名のハッシュによって、グラフごとに最大32個のバケットに振り分けられます |
| アドレス付け | バケットのソート済みN-Triplesが1つのモジュールになり、その本体のSHA-256で名前が付きます: `projects/{project_id}/knowledge/graph-modules/{digest}.nt` |
| 再利用 | 前のバージョンがすでに持っているダイジェストのモジュールは、再度書き込まれません |
| マニフェスト | バージョンフォルダー内の`graph-modules.json`が、`ontology`と`mapping`のモジュールを列挙します |

分析ステートマシンの`LoadGraph`ステップと、それ以外のすべての公開は、新しいバージョンに対してグラフローダーを呼び出します。

```
グラフローダー（project_id, version）
  ├─ バージョンが`published`ではない      → スキップ（候補は適用されたときにロードされる）
  ├─ グラフ名をDynamoDBに登録
  ├─ まだNeptuneにない各モジュール: SHA-256をチェックし、そのモジュールグラフに挿入
  ├─ 1回の更新: バージョングラフをCLEARし、各モジュールグラフをそこにADD
  │    （オントロジーとマッピングが同時に見えるようになる）
  ├─ 成功 → graph_loaded: true、続いて品質チェック
  └─ 失敗 → 再試行し、その後graph_errorをバージョンに記録
```

| 項目 | 値 |
|------|-------|
| モジュールサイズの上限 | モジュールあたり30 MiB、更新リクエストあたり32 MiB |
| 試行回数 | 1回の呼び出しの中で最大3回、バックオフ付き |
| Lambda | タイムアウト10分、メモリ2048 MB、グラフVPCの分離サブネット内 |
| 文書グラフ | 1回のリクエストで置き換えます: `CLEAR SILENT GRAPH`の後に`INSERT DATA`（上限32 MiB） |
| マニフェストのないバージョン | `ontology.ttl`と`mapping.ttl`から直接ロードされます |

ロードが失敗しても、公開が失敗することはありません。そのバージョンは有効であり、スナップショットから質問に回答します。バージョンのレコードには`graph_error`が示されます。

---

## 文書グラフとリンク

文書グラフは、1つの文書の分析で見つかった内容を記述したグラフで、分析バージョンごとに1つあります。このグラフは、文書ノード、エンティティ（文書が名前を挙げているもの）、エンティティ間の関係、および種類が`definition`、`rule`、`metric`、`fact`のいずれかであるステートメント（`kn:Statement`）を保持します。エンティティは、ナレッジの概念か、文書が提案する概念で型付けされます。文書が提案する概念は、文書スコープのIRI（その文書のIRIの配下に作られるIRI）を持ちます。すべての言及、関係、ステートメントはセグメント（文書を分割した断片の1つ）を指し、引用された言葉を持ちます（`kn:segment`と`kn:quote`を持つ`kn:evidence`）。グラフは分析の隣にTurtleとして書き込まれ（文書のプレフィックス配下の`analysis/v{NNNN}.ttl`）、その分析バージョンが文書の表示対象になる前にロードされます。

エンティティのIRIは、モデルを使わずに固定のルールで決まるため、同じ入力からは常に同じIRIが得られます。

| 解決方法 | 条件 | IRI |
|-------------|------|-----|
| `key`、`code` | 名前、別名、または属性値が、その概念についてデータベースが保持するキー値であるか、コード一覧にあるコードの名前である場合 | 概念インスタンスのIRI、`entity/{concept}/{key}` |
| `term` | プロジェクトの用語がそのエンティティを名指しし、その値を指している場合 | 同じインスタンスIRI |
| `document` | 何も一致しなかった場合 | その文書にスコープされたIRI |

一致が2つ以上ある場合、その中から選ぶことはしません。それらは`kn:maybeSameAs`の候補として記録されます。例外は、そのうちちょうど1つが概念自身のテーブル（各行がその概念のインスタンスであるテーブル）のキーである場合で、その1つが採用されます。文書から引用された言葉ではなく、モデルが書いた言葉だけに基づく一致では、グラフ上で文書スコープのIRIが保たれます。以下のリンク付けの後、ある概念の一種と判定されたエンティティは、その名前がその概念自身のテーブルでちょうど1行に一致する場合、その行のインスタンスIRIを受け取ります。

リンクは、文書のエンティティをナレッジ項目に結び付けるものです。文書が公開された後、モデルが各エンティティを、それに最も近いナレッジ項目と照らし合わせて判定します。エンティティがその項目そのものか（`same`）、その項目のインスタンスまたはより狭い種類か（`kind_of`）、関連があるだけか（`related`）を判定します。

| 項目 | 値 |
|------|-------|
| 対象の種類 | 概念、用語、テーブル、列、指標 |
| 判定 | `same`、`kind_of`、`related`のいずれかで、確信度が付きます |
| 人を介さずに採用されるもの | 確信度0.85以上の`same`または`kind_of` |
| それ以外のすべて | `proposed`として保存されます。1つのエンティティでその確信度に達した`same`リンクが2つ以上ある場合は、すべて提案のまま残されます |
| バッチ | モデル呼び出し1回あたり20エンティティ、エンティティあたり5候補、文書あたり最大400エンティティ |
| 保存 | `analysis/v{NNNN}.links.json`に保存され、その後、文書グラフが再度書き込まれてロードされます |

採用されたリンクは、対応するSKOSのマッチ（`same`には`skos:exactMatch`、`kind_of`には`skos:broadMatch`）として書き込まれ、加えて、オントロジーグラフ内のその項目自身のIRIへの単純な`kn:linkedTo`トリプルが1つ書き込まれます（列の場合は、そのテーブルへのトリプルも書き込まれます）。採用済みか提案かにかかわらず、すべてのリンクは、`kn:target`、`kn:relation`、`kn:status`、`kn:confidence`、および理由を持つ`kn:link`ノードでもあります。以下は、説明用のIDを使った簡略化した抜粋です。

```turtle
@prefix kn:   <urn:knoria:vocab#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .

<urn:knoria:PROJECT_ID:document/DOC_ID/statement/s1> a kn:Statement ;
    kn:kind "rule" ;
    rdfs:comment "A film is returned within its rental period."@en ;
    kn:about <urn:knoria:PROJECT_ID:document/DOC_ID/entity/e1> ;
    kn:inDocument <urn:knoria:PROJECT_ID:document/DOC_ID> ;
    kn:evidence [ kn:segment <urn:knoria:PROJECT_ID:document/DOC_ID/segment/3> ;
                  kn:quote "Films must be returned within the rental period." ] .

<urn:knoria:PROJECT_ID:document/DOC_ID/entity/e1> rdfs:label "rental period" ;
    skos:exactMatch <urn:knoria:PROJECT_ID:column/sakila__film/rental_duration> ;
    kn:linkedTo <urn:knoria:PROJECT_ID:column/sakila__film/rental_duration>,
                <urn:knoria:PROJECT_ID:table/sakila__film> .
```

文書グラフとオントロジーグラフは、このようにしてつながります。リンクは、ナレッジ自体を何も変更しません。**ナレッジグラフ**画面とMCPの探索ツールでは、採用されたリンクは確認済みのつながりとして、確信度0.7以上の`related`リンクは候補として現れます。エンティティを生成する分析については、[文書](./documents.md)を参照してください。

---

## グラフを読むもの

回答時にグラフから読むものは2つあります。回答の裏付けとなる文書の根拠と、質問に回答する前に読む文書のルールです。どちらもグラフリーダーLambdaが読み取り、回答時にNeptuneへクエリを発行するのはこの関数だけです。そのクエリは固定されており、埋め込まれるのはIRIと語だけです。また、受け付けるグラフ名は、プロジェクト自身の`graph/document/`プレフィックス配下のものだけです。

| 読み取り | 返す内容 | 上限 |
|------|-----------------|--------|
| 回答の裏付けとなる文書の根拠 | 回答の条件が選んだインスタンス（たとえば条件で指定された特定の顧客）についてのステートメント、回答が使った指標と用語の定義、回答が読んだテーブル、列、指標にリンクされた文書エンティティについてのステートメント | 根拠は最大8件、問い合わせるナレッジ項目は12件、インスタンス用の文書グラフは24個、全体で30秒 |
| 質問に回答する前に読む文書のルール | 質問のために選択されたテーブル、それらのテーブルが持つ概念とその上位の概念、およびそれらのテーブルを指す用語にリンクされたエンティティについての、種類が`rule`、`definition`、`metric`のステートメント | ステートメントは最大8件、3秒以内 |

どちらの読み取りも、すべてのデータを読める人の質問でのみ実行されます。文書は、どのテーブルについても記述している可能性があるため、データの一部だけに制限されたメンバーには見せないからです。読み取りが失敗するか間に合わなかった場合、質問は読み取りの結果なしでそのまま進みます。根拠の読み取りが不完全だった回答は、その旨を示します。リンクの読み取りは、採用されたリンクだけをたどります。最初の問い合わせでは、クエリはグラフを指定せず、要求したグラフ以外のグラフの行は捨てられます（以下の項目は説明用です）。

```sparql
PREFIX kn: <urn:knoria:vocab#>
SELECT DISTINCT ?g ?node ?named WHERE {
  VALUES ?item { <urn:knoria:PROJECT_ID:table/sakila__rental> }
  GRAPH ?g { ?named kn:linkedTo ?item . ?node kn:about ?named . }
} LIMIT 64
```

### 品質チェック

品質チェックは、プロジェクトのグラフが4つの条件を満たしているかを確認します。すべての概念にラベルがあること、すべてのステートメントに引用文があることなどです。条件はSHACLシェイプとして書かれています（SHACLは、グラフが満たすべき形を記述するW3C標準です）。バージョンをロードするたびに、グラフローダーはプロジェクトのグラフをこの4つのシェイプに照らして検証し、その要約をバージョンレコードの`graph_quality`として保存します。このチェックは、Neptuneから読み戻したものではなく、公開されたファイル（スナップショットから再構築したオントロジーと、S3にある分析済みの各文書のTurtle）を対象にします。チェックが失敗しても、ロードは取り消されません。シェイプは、Webアプリの**オントロジーとしてダウンロード**（**品質チェックの形(SHACL)**）からダウンロードできます。

| シェイプ | チェック内容 |
|-------|--------|
| `ConceptLabels` | すべての概念が、プロジェクトの各言語のラベルを持つこと |
| `ConceptHierarchy` | どの概念も、上位の概念をたどって自分自身の一種にならないこと |
| `LinkTargets` | 文書エンティティのリンク先が、オントロジーが保持する概念、テーブル、列、用語、指標のいずれかであること |
| `StatementEvidence` | すべてのステートメントが引用文を持ち、自身の文書を示していること |

### Neptuneを読まないもの

| コンポーネント | 代わりに読むもの |
|-----------|---------------|
| SQLのコンパイル（QuerySpec、モデルが書いたSQL） | `snapshot.json` |
| Ontop | S3の`mapping.ttl`、`ontology.ttl`、`ontop-metadata.json` |
| **ナレッジグラフ**画面とMCPの探索ツール | スナップショット、文書の分析、リンクファイルから投影されたプロジェクトグラフ |

---

## Ontop

OntopはOBDAエンジンです。グラフ用のクエリ言語であるSPARQLで書かれたクエリを、マッピングに従ってSQLに変換します。Knoriaは、Ontopを使ってバージョンのマッピングを仮想グラフとして提供します。SPARQLが入力され、SQLが出力されます。データのトリプルが保存されることは一切ありません。Ontopは2番目の回答経路であり、QuerySpecの後、モデルが書くSQLの前に試されます（[回答](./answering.md)を参照）。Ontopはオプションのスタックで、デプロイ時に`KNORIA_ONTOP`で有効にします。

```
質問 → モデルがマッピングのクラスとプロパティに対するSPARQLを書く
  → Translator Lambda → ECS Fargate上のOntop（クエリの書き換えのみ）
  → SQL → 行ビューを展開 → 他のすべての回答と同じファイアウォールと実行器
```

モデルには、テーブルごとに1つのクラスと、列ごとおよび測定された結合ごとに1つのプロパティが見えます。そのため、クエリは次のような形になります（説明用）。

```sparql
SELECT ?customer (COUNT(?rental) AS ?rentals) WHERE {
  ?rental a <urn:knoria:PROJECT_ID:table/sakila__rental> ;
          <urn:knoria:PROJECT_ID:join/sakila__rental-%3Esakila__customer%3Acustomer_id> ?customer .
}
GROUP BY ?customer
```

| 項目 | 値 |
|------|-------|
| エンジン | ECS Fargate上のOntop 5.5.0（ARM64、2 vCPU、8192 MiB）。グラフVPCの分離サブネットで1タスク |
| プロセス | プロジェクトとナレッジバージョンの組ごとに1つのOntopプロセスが、必要に応じて起動されます。スタックは同時に8個まで許可し（`KNORIA_ONTOP_PROCESSES`）、それぞれのヒープは640 MBです |
| 入力 | S3からコピーした、そのバージョンの`mapping.ttl`、`ontology.ttl`、`ontop-metadata.json` |
| データベース接続 | なし。JDBC URLはプレースホルダーであり、Ontopは`ontop-metadata.json`で宣言されたキーをもとに変換します |
| ネットワーク | ポート8080。グラフクライアントのセキュリティグループ（グラフローダー、グラフリーダー、Translator Lambdaに付くセキュリティグループ）からのみ到達でき、プライベートDNSで検出されます |
| Translator Lambda | ワーカーはグラフVPCの外にあるため、この関数がワーカーのSPARQLクエリをOntopに渡します。タイムアウト110秒。SQLを返すだけで、実行はしません |

クエリが行を返しえないことをOntopがマッピングだけから証明した場合、この経路では回答されず、質問は次の経路に渡されます。回答済みの質問は、並べて比較するために、Ontop経由でも回答できます（`POST .../questions/{question_id}/compare`）。

---

## グラフの探索

Webアプリでは、**ナレッジグラフ**画面が有効なナレッジバージョンを描画します。以前のバージョンや候補のバージョンを選んで開くこともできます。ツールバーには、**ナレッジを検索**、**グラフ**と**3Dモデル**を切り替える**表示形式**スイッチ、および**概念**、**テーブル**、**指標**などの件数チップがあります。有効なバージョンを**グラフ**で表示しているときは、文書とウェブページが述べている内容も表示します。**出典**は**文書**、**ウェブ**、**DB**で絞り込み、**観点**は**業務概念**、**データ構造**、**API**を切り替え、**知識の全一覧**はすべてを一覧表示します。項目を選択すると、その**関連する知識**と**原文の根拠**が表示されます。異なる文書に、概念も名前も同じエンティティがある場合、同じものかどうかはまだ分かりません。編集者が**同じものにする**または**別のものにする**を選ぶまで、そのペアは**同じものかもしれない**と表示されます。編集者は**ナレッジを更新**を選んで、接続されたソースの現在の状態からこのビューを更新できます。

![グラフ表示のナレッジグラフ画面で概念Repeat buyerを選択した状態: 右に関連する知識と原文の根拠](../assets/knowledge-graph.png)

2つの読み取り専用MCPツールが、エージェントに同じビューを提供します（[MCP](./mcp.md)を参照）。

| ツール | 入力 | 返す内容 |
|------|-------|---------|
| `explore_project_knowledge` | `project_id`、`query`または`node`のID、`manifest`、`offset`、`limit`（既定20） | ノード、リンク、原文どおりの出典の根拠。返された`basis`内の`manifest`を以降の呼び出しに渡すと、同じ状態を対象に探索を続けられます |
| `get_related_knowledge` | `project_id`と、`document_id`、`table`、`metric`のうちちょうど1つ | 文書の場合: その文書の言葉が結び付けられたデータと、同じものを名指ししている他の文書。テーブルまたは指標の場合: それについての文書 |

これらのツールが返す出典の主張は、引用した出典にそう書かれていることを伝えるものです。その内容をSQLの定義、フィルター、結合、識別子として使ってよいという承認ではありません。

---

## インフラストラクチャ

グラフスタックは、グラフVPCとNeptuneクラスターで構成されます。オプションのOntopスタックとは異なり、常にデプロイされます。

| 項目 | 値 |
|------|-------|
| VPC | 2つのアベイラビリティーゾーン、分離サブネットのみ、NATゲートウェイなし |
| エンドポイント | S3とDynamoDBのゲートウェイエンドポイント |
| Neptune | Serverless、エンジンバージョン`1.4.8.0`、インスタンスクラス`db.serverless` |
| キャパシティ | 1〜2.5 NCU（Neptuneキャパシティユニット）。Neptune Serverlessは、ゼロまでスケールダウンしません |
| 認証 | IAM。クライアントは、ポート8182のサービス`neptune-db`に対するSPARQLリクエストにSigV4で署名します |
| 暗号化 | ストレージ暗号化が有効 |
| 保護 | 削除保護が有効。スタックを削除しても、クラスターとインスタンスは保持されます |
| バックアップ | 7日分の日次バックアップ |
| ネットワークアクセス | Neptuneのセキュリティグループは、グラフクライアントのセキュリティグループからのTCP 8182だけを受け付け、アウトバウンドトラフィックは許可しません |

| 関数 | ロール | 設定 |
|----------|------|----------|
| グラフローダー | グラフへの唯一の書き込み元: `neptune-db:connect`、`ReadDataViaQuery`、`WriteDataViaQuery`、`DeleteDataViaQuery` | タイムアウト10分、メモリ2048 MB |
| グラフリーダー | `neptune-db:connect`と`neptune-db:ReadDataViaQuery`のみ | タイムアウト30秒、メモリ512 MB |

どちらも、グラフクライアントのセキュリティグループを付けて、分離サブネット内で実行されます。デプロイの手順とスタックの一覧は、[デプロイ](./deployment.md)にあります。
