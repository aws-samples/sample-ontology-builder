import { useCallback, useRef } from 'react';

/**
 * Whether this browser bends a backdrop through an SVG filter. Only Chromium does
 * (backdrop-filter: url(#…)); the others are given frosted glass of the same shape.
 */
export function refracts(nav: Navigator = navigator): boolean {
  const brands = (nav as Navigator & { userAgentData?: { brands?: { brand: string }[] } })
    .userAgentData?.brands;
  return Boolean(brands?.some((b) => b.brand === 'Chromium'));
}

/** Marks the page for refraction when the browser can do it; called once at start. */
export function markRefraction(root: HTMLElement = document.documentElement) {
  if (refracts()) root.dataset.refract = '';
}

/**
 * The lens every refracting glass surface shares: a slow, low-frequency displacement of
 * what lies behind, so light bends at a surface as through thick glass. Mounted once.
 */
export function GlassDefs() {
  return (
    <svg width="0" height="0" aria-hidden="true" focusable="false" style={{ position: 'absolute' }}>
      <filter id="knoria-lens" x="-10%" y="-10%" width="120%" height="120%">
        <feTurbulence type="fractalNoise" baseFrequency="0.006 0.009" numOctaves="2" seed="7" />
        <feGaussianBlur stdDeviation="6" result="map" />
        <feDisplacementMap
          in="SourceGraphic"
          in2="map"
          scale="38"
          xChannelSelector="R"
          yChannelSelector="G"
        />
      </filter>
    </svg>
  );
}

/**
 * The highlight on a glass surface follows the pointer: sets --mx and --my on the
 * element, at most once a frame.
 */
export function useSpecular<T extends HTMLElement>() {
  const frame = useRef(0);
  return useCallback((event: React.PointerEvent<T>) => {
    const target = event.currentTarget;
    const { clientX, clientY } = event;
    cancelAnimationFrame(frame.current);
    frame.current = requestAnimationFrame(() => {
      const box = target.getBoundingClientRect();
      target.style.setProperty('--mx', `${clientX - box.left}px`);
      target.style.setProperty('--my', `${clientY - box.top}px`);
    });
  }, []);
}
