export default {
  toEnd: '맨 아래로',
  language: { label: '화면 언어' },
  loading: '불러오는 중',
  close: '닫기',
  configFailed: '설정을 불러오지 못했습니다: {{message}}',
  shell: {
    allProjects: '모든 프로젝트',
    backToProjects: '모든 프로젝트로 돌아가기: {{name}}',
    brand: 'Knoria 프로젝트',
  },
  account: { label: '계정: {{name}}', signOut: '로그아웃' },
  auth: { failed: '로그인에 실패했습니다: {{message}}', signingIn: '로그인 중' },
  job: {
    deadlinePassed: '제한 시간 안에 끝나지 않아 중단된 것으로 봅니다. 다시 시도해 주세요.',
    startFailed: '시작하지 못했습니다. 잠시 뒤 다시 시도해 주세요.',
  },
  upload: { failed: '업로드 실패 ({{status}})', disconnected: '업로드 중 연결이 끊겼습니다.' },
} as const;
