import type { Messages } from '../../messages';
import type ko from '../ko/agent';
export default {
  title: '確認した内容',
  thinking: '質問に必要な知識とツールを選んでいます',
  waiting: '実行中のデータ照会が終わるのを待っています',
  cancelled: '停止しました',
  completed: '確認完了',
  failed: '完了できなかった確認があります',
  resume: '再接続',
  result: 'データ結果 {{number}} を開く',
  calls: 'ツール {{count}} 回',
  repeated: '{{count}}回',
  models: 'モデル {{count}} 回',
  cost: '推定モデル費用',
  tools: {
    list_metrics: '関連する指標を探す',
    get_metric: '指標の定義を確認',
    describe_knowledge: 'データ構造を確認',
    get_source_context: 'データの説明資料を確認',
    list_documents: '関連する文書を探す',
    search_documents: '文書の内容を検索',
    get_document_knowledge: '文書の知識を確認',
    get_document_evidence: '原文の根拠を確認',
    ask: 'データを照会',
    get_question: '照会結果を確認',
    reply: '選択した基準で再照会',
  },
} satisfies Messages<typeof ko>;
