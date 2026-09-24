export default {
  loading: '프로젝트를 불러오는 중',
  heading: '지식을 연결하고, 답을 발견하세요.',
  lede: '데이터·문서·API를 하나의 맥락으로 엮어, 질문을 근거 있는 답으로 이어갑니다.',
  new: '새 프로젝트',
  search: '프로젝트 검색',
  searchPlaceholder: '이름 또는 설명으로 검색',
  clearSearch: '검색 지우기',
  sort: '프로젝트 정렬',
  sortRecent: '최근 업데이트',
  sortName: '이름순',
  errorTitle: '확인이 필요합니다',
  retry: '다시 시도',
  noMatch: '일치하는 프로젝트가 없습니다',
  noMatchHint: '다른 검색어를 입력해 주세요.',
  create: {
    intro:
      '프로젝트는 하나의 업무 영역입니다. 데이터베이스와 문서를 연결하면 그 안의 개념과 관계가 하나의 지식으로 엮이고, 그 지식 위에서 질문하고 근거 있는 답을 받습니다.',
    name: '이름',
    namePlaceholder: '예: 게임 매출·유저 분석',
    nameHint: '함께 쓰는 사람들이 알아보기 쉬운 이름으로 지어 주세요.',
    description: '설명',
    descriptionPlaceholder: '예: term_01·game_04_ko의 매출, 결제 유저, 재화 흐름을 묻고 답합니다.',
    descriptionHint:
      '무엇을 알고 싶은지 적어 두면, 동료가 이 프로젝트를 이해하기 쉽습니다. 나중에 바꿀 수 있습니다.',
    nextTitle: '만든 뒤에는',
    next: {
      connect: {
        title: '데이터 연결',
        caption: 'Glue·S3 Tables·JDBC·CSV를 연결하면 테이블을 분석해 지식을 만듭니다',
      },
      documents: {
        title: '문서 올리기',
        caption: '정책·기획 문서에서 개념과 정의를 뽑아 데이터에 잇습니다',
      },
      ask: {
        title: '질문하기',
        caption: '말로 물으면 지식을 거쳐 SQL로 답하고, 모르는 말은 되물어 배웁니다',
      },
    },
    cancel: '취소',
    submit: '만들기',
    creating: '만드는 중',
  },
  welcome: {
    greetingName: '{{name}}님, 환영합니다',
    greeting: '환영합니다',
    title: '첫 프로젝트를 만들어 볼까요?',
    lede: '프로젝트에 데이터베이스·CSV·문서·API를 연결하면, 그 안의 개념과 관계가 하나의 지식으로 엮입니다. 연결한 지식 위에서 질문하고 근거 있는 답을 받아 보세요.',
    create: '첫 프로젝트 만들기',
  },
  card: {
    open: '{{name}} 프로젝트 열기',
    openShort: '열기',
    noDescription: '아직 설명이 없습니다.',
    updated: '업데이트',
  },
} as const;
