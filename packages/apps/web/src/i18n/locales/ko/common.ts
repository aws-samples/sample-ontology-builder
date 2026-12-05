export default {
  refusalParameters: {
    period: '기간',
    partition: '파티션',
    referenceDay: '기준일',
    timeGrain: '시간 단위',
    share: '비중',
    cumulative: '누적',
    sum: '합',
    dimension: '기준',
    measure: '측정값',
    condition: '조건',
    none: '없음',
    unanswerable: '답할 수 없는 질문입니다.',
    nextPeriodUnavailable: ' 그 다음 기간은 아직 없습니다. 끝난 기간으로 물어 주세요.',
  },
  toEnd: '맨 아래로',
  textLimit: {
    count: '{{length}} / {{limit}}자',
    over: '{{length}}자입니다. {{limit}}자까지 보낼 수 있으니 줄여 주세요.',
  },
  textPreparing: '번역 준비 중',
  textPreparingNote: '이 언어의 문구를 아직 준비하는 중입니다. 원래 언어로 표시합니다.',
  language: { label: '화면 언어' },
  theme: { label: '화면 테마', system: '시스템', light: '라이트', dark: '다크' },
  loading: '불러오는 중',
  close: '닫기',
  configFailed: '설정을 불러오지 못했습니다: {{message}}',
  shell: {
    projectList: '프로젝트 목록',
    allProjects: '모든 프로젝트',
    backToProjects: '모든 프로젝트로 돌아가기: {{name}}',
    brand: 'Knoria 프로젝트',
  },
  account: { theme: '테마', language: '언어', label: '계정: {{name}}', signOut: '로그아웃' },
  auth: {
    failed: '로그인에 실패했습니다: {{message}}',
    signingIn: '로그인 중',
    again: '다시 로그인',
  },
  load: { failed: '불러오지 못했습니다', retry: '다시 시도' },
  notFound: {
    title: '찾는 화면이 없습니다',
    body: '주소가 바뀌었거나, 삭제된 프로젝트이거나, 볼 권한이 없는 곳일 수 있습니다.',
    home: '모든 프로젝트로',
  },
  crashed: {
    title: '화면을 그리다 문제가 생겼습니다',
    body: '다시 불러오면 대부분 해결됩니다. 계속되면 이 주소와 함께 알려 주세요.',
    reload: '다시 불러오기',
    windowTitle: '이 창을 그리다 문제가 생겼습니다',
    windowBody:
      '창을 닫으면 프로젝트는 그대로 쓸 수 있습니다. 계속되면 이 주소와 함께 알려 주세요.',
  },
  refused: {
    incomplete: '받은 데이터가 온전하지 않습니다. 다시 불러와 주세요.',
    baseMoved:
      '지식이 v{{base_version}}에서 v{{active_version}}로 바뀌었습니다. 무엇이 바뀌는지 다시 확인한 뒤 적용해 주세요.',
    impactStale: '영향을 확인한 뒤 지식이 v{{active_version}}로 바뀌었습니다. 다시 확인해 주세요.',
    editInvalid: '원천에서 확인되지 않는 지표가 있어 적용하지 않았습니다. {{problems}}',
    verifyRetry: '원천이 지금 확인에 답하지 못해 적용하지 않았습니다. 잠시 뒤 다시 적용해 주세요.',
    verifyTooMany:
      '한 번에 확인할 수 있는 지표는 {{most}}개입니다({{edited}}개). 나눠서 적용해 주세요.',
  },
  agentError: {
    failed: '에이전트 실행을 완료하지 못했습니다.',
    timeLimit: '실행 시간 한도에 도달했습니다.',
    contextLimit: '이번 질문의 문맥 한도에 도달했습니다.',
    modelCallLimit: '모델 호출 한도에 도달했습니다.',
    toolCallLimit: '도구 호출 한도에 도달했습니다.',
    questionLimit: '이번 턴의 데이터 질문 한도에 도달했습니다.',
    responseLimit: '모델의 응답 길이 한도에 도달했습니다.',
    scopeChanged: '데이터 접근 범위가 바뀌어 답변을 중단했습니다.',
    knowledgeChanged: '지식 버전이 바뀌었습니다. 새 질문에서 다시 확인해 주세요.',
    clarificationScopeChanged: '되묻기의 데이터 접근 범위가 바뀌었습니다.',
    choiceMissing: '이어갈 선택지를 찾을 수 없습니다.',
    evidenceMissing: '답변 구간의 근거를 확인하지 못했습니다.',
  },
  job: {
    deadlinePassed: '제한 시간 안에 끝나지 않아 중단된 것으로 봅니다. 다시 시도해 주세요.',
    startFailed: '시작하지 못했습니다. 잠시 뒤 다시 시도해 주세요.',
    cancelled: '차례를 기다리던 중 가져오기가 취소되어 분석하지 않았습니다.',
    budgetReached:
      '가져오기의 모델 비용이 상한에 닿아 읽지 않았습니다. 그 전에 읽은 문서는 그대로 둡니다.',
    outOfScope: '읽을 수 있는 범위 밖의 테이블입니다.',
    scopeTooFine:
      '읽을 수 있는 테이블이 너무 잘게 정해져 있어 질문에 답할 수 없습니다. 프로젝트 소유자에게 알려 주세요.',
    transcriptionOff:
      '이 프로젝트는 음성·영상 받아쓰기를 끄고 있어 분석하지 않았습니다. 프로젝트 소유자가 프로젝트 설정에서 켜면 분석합니다.',
    notTranscribable:
      '이 형식의 녹음은 받아쓸 수 없습니다. MP4, MP3, WAV, M4A, FLAC, WebM으로 올려 주세요.',
    noTranscriber: '이 환경에서는 음성·영상을 받아쓸 수 없습니다.',
  },
  upload: { failed: '업로드 실패 ({{status}})', disconnected: '업로드 중 연결이 끊겼습니다.' },
  landing: {
    title: '데이터를 지식으로, 질문을 답으로',
    pitch:
      '테이블과 문서를 분석해 프로젝트의 지식으로 정리하고, 그 지식으로 질문에 답합니다. 모든 답은 무엇을 읽고 어떻게 셌는지 함께 보여줍니다.',
    chip: { knowledge: '분석해 쌓는 지식', ask: '말로 묻는 질문', basis: '근거가 붙은 답' },
    signIn: '로그인하고 시작하기',
    going: '로그인 화면으로 가는 중',
    footer: '지식에서 나온 답, 근거와 함께.',
  },
} as const;
