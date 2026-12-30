import '@testing-library/jest-dom/vitest';
import { configure } from '@testing-library/react';
import i18n, { ready } from './i18n';

// The screens are written and tested in Korean; the browser here says en-US.
// After the language the browser says (en-US) has come, or it would arrive after this.
await ready;
await i18n.changeLanguage('ko');

// jsdom does not implement modal dialogs; model just the open state.
HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) {
  this.open = true;
};
HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) {
  this.open = false;
  this.dispatchEvent(new Event('close'));
};

// jsdom does not lay out, so it has no scrolling.
Element.prototype.scrollIntoView ??= function scrollIntoView() {};

// A draft is kept in the browser's storage; each test starts without one.
afterEach(() => {
  localStorage.clear();
  sessionStorage.clear();
});

// A find or waitFor gives up after this long, not the default second: a full run beside
// the other packages' suites on a busy machine can take longer than a second to render,
// and a test that is ready still passes at once.
configure({ asyncUtilTimeout: 5000 });
// jsdom does not lay out or paint: observers that never report, and a canvas with no
// context (components/useAmbient then draws nothing). Tests that need them stub their own.
globalThis.ResizeObserver ??= class {
  observe() {}
  unobserve() {}
  disconnect() {}
} as unknown as typeof ResizeObserver;
globalThis.IntersectionObserver ??= class {
  observe() {}
  unobserve() {}
  disconnect() {}
  takeRecords() {
    return [];
  }
} as unknown as typeof IntersectionObserver;
HTMLCanvasElement.prototype.getContext = (() =>
  null) as typeof HTMLCanvasElement.prototype.getContext;
