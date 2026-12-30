import { expect, type Locator, type Page } from '@playwright/test';

/** Turns the wheel over what is under the pointer as a hand does, turn after turn, until `box`
 * has gone as far as it goes. One turn, however far it says, goes a little way in Firefox. */
export async function wheelToEdge(page: Page, box: Locator, way: 'up' | 'down') {
  await expect
    .poll(
      async () => {
        await page.mouse.wheel(0, way === 'up' ? -400 : 400);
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
