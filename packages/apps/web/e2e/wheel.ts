import { expect, type Locator, type Page } from '@playwright/test';

/** Turns the wheel over what is under the pointer until `box` has gone as far as it goes. In
 * Firefox one turn, however far it says, goes no farther than about a page of the box (16px of
 * one that shows 50), so it is turned there as often as a hand does before looking again. */
export async function wheelToEdge(page: Page, box: Locator, way: 'up' | 'down') {
  const turns = page.context().browser()?.browserType().name() === 'firefox' ? 10 : 1;
  await expect
    .poll(
      async () => {
        await Promise.all(
          Array.from({ length: turns }, () => page.mouse.wheel(0, way === 'up' ? -400 : 400)),
        );
        return box.evaluate(
          (el, way) =>
            way === 'up' ? el.scrollTop : el.scrollHeight - el.clientHeight - el.scrollTop,
          way,
        );
      },
      { intervals: [50], timeout: 15_000 },
    )
    .toBeLessThanOrEqual(2);
}
