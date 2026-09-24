import '@testing-library/jest-dom/vitest';
import i18n from './i18n';

// The screens are written and tested in Korean; the browser here says en-US.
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

// A draft is kept in localStorage; each test starts without one.
afterEach(() => localStorage.clear());
