import { Plus } from 'lucide-react';
import { Button } from '../../components/Button';

/**
 * The whole projects screen when the user has no projects yet. It replaces the
 * heading and the grid: a "모든 프로젝트" list over nothing reads as broken.
 *
 * Lines rise one after another at the line level, never per character, which
 * would break Hangul apart mid-animation. Reduced motion shows the final state.
 */
export function WelcomeFirstProject({ name, onCreate }: { name: string; onCreate: () => void }) {
  const greeting = name.trim() ? `${name.trim()}님, 환영합니다` : '환영합니다';
  return (
    <section className="welcome">
      <div
        className="welcome-rise welcome-mark"
        style={{ animationDelay: '50ms' }}
        aria-hidden="true"
      >
        <span />
        <img src="/brand-mark.svg" alt="" />
        <span />
      </div>
      <p className="welcome-rise welcome-greeting" style={{ animationDelay: '150ms' }}>
        {greeting}
      </p>
      <h1 className="welcome-rise welcome-title" style={{ animationDelay: '300ms' }}>
        첫 프로젝트를 만들어 볼까요?
      </h1>
      <p className="welcome-rise welcome-lede" style={{ animationDelay: '450ms' }}>
        프로젝트에 데이터베이스·CSV·문서·API를 연결하면, 그 안의 개념과 관계가 하나의 지식으로
        엮입니다. 연결한 지식 위에서 질문하고 근거 있는 답을 받아 보세요.
      </p>
      <div className="welcome-rise" style={{ animationDelay: '600ms' }}>
        <Button className="welcome-create" onClick={onCreate}>
          <Plus size={18} aria-hidden="true" />첫 프로젝트 만들기
        </Button>
      </div>
    </section>
  );
}
