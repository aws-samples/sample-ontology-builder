import { expect, test, type Locator, type Page } from '@playwright/test';

/** Exercise real navigation and body scrolling without auto-scrolling the footer. */
export async function expectChoiceThreadScroll(
  page: Page,
  card: Locator,
  viewport: { width: number; height: number },
  tabName = '검토',
) {
  await page.setViewportSize(viewport);
  const thread = page.locator('.question-thread');
  const panel = card.getByRole('tabpanel');
  const footer = card.locator('.scope-selection-footer');
  const tabs = card.getByRole('tab');
  await expect(card).toHaveAttribute('data-choice-layout', '');
  await expect(thread).toHaveCSS('mask-image', 'none');

  const contentNotCovered = async () => {
    const layout = await panel.evaluate((node) => {
      const body = node.getBoundingClientRect();
      const controls = node
        .closest('.scope-selection')!
        .querySelector('.scope-selection-footer')!
        .getBoundingClientRect();
      return { bodyBottom: body.bottom, controlsTop: controls.top };
    });
    if (layout.controlsTop < layout.bodyBottom - 1)
      await page.screenshot({
        path: test.info().outputPath('choice-content-overlap.png'),
      });
    expect(
      layout.controlsTop,
      'Navigation must stay outside the scrolling question body',
    ).toBeGreaterThanOrEqual(layout.bodyBottom - 1);
  };

  const controlsVisible = async () => {
    const threadBox = (await thread.boundingBox())!;
    const composerBox = (await page.locator('.question-compose-area').boundingBox())!;
    for (const button of await footer.getByRole('button').all()) {
      await expect(button).toBeInViewport({ ratio: 1 });
      const box = (await button.boundingBox())!;
      expect(box.y).toBeGreaterThanOrEqual(threadBox.y - 1);
      expect(box.y + box.height).toBeLessThanOrEqual(threadBox.y + threadBox.height + 1);
      expect(box.y + box.height).toBeLessThanOrEqual(composerBox.y + 1);
      const blocked = await button.evaluate((node) => {
        const box = node.getBoundingClientRect();
        return [0.25, 0.5, 0.75].flatMap((fraction) =>
          [box.y + box.height / 2, box.bottom - 3].flatMap((y) => {
            const x = box.x + box.width * fraction;
            const hit = document.elementFromPoint(x, y);
            return hit !== null && (hit === node || node.contains(hit))
              ? []
              : [
                  {
                    button: node.textContent,
                    x,
                    y,
                    hit: hit?.outerHTML.slice(0, 200),
                  },
                ];
          }),
        );
      });
      if (blocked.length)
        await page.screenshot({
          path: test.info().outputPath('choice-footer-blocked.png'),
        });
      expect(
        blocked,
        'Footer controls must remain above the composer and free of overlays',
      ).toEqual([]);
    }
  };

  // Use the final item's real Review button. Measuring before a locator click
  // could let Playwright hide the bug by scrolling a moved footer into view.
  await tabs.nth((await tabs.count()) - 2).click();
  await expect(panel).toHaveCSS('overflow-y', 'auto');
  await controlsVisible();
  const cardHeightBeforeReview = (await card.boundingBox())!.height;
  const beforeReview = (await footer.boundingBox())!.y;
  const reviewButton = footer.getByRole('button', {
    name: '검토',
    exact: true,
  });
  const reviewBox = (await reviewButton.boundingBox())!;
  await page.mouse.click(reviewBox.x + reviewBox.width / 2, reviewBox.y + reviewBox.height / 2);
  await expect(card.getByRole('tab', { name: '검토', exact: true })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  await expect
    .poll(async () => Math.abs((await footer.boundingBox())!.y - beforeReview))
    .toBeLessThanOrEqual(1);
  expect(Math.abs((await card.boundingBox())!.height - cardHeightBeforeReview)).toBeLessThanOrEqual(
    1,
  );
  await controlsVisible();
  await contentNotCovered();

  const targetTab = card.getByRole('tab', { name: tabName, exact: true });
  if ((await targetTab.getAttribute('aria-selected')) !== 'true') await targetTab.click();
  await expect(panel).toHaveCSS('overflow-y', 'auto');
  await expect.poll(() => panel.evaluate((node) => node.scrollTop)).toBe(0);
  await controlsVisible();
  const bodyTop = () => panel.evaluate((node) => node.scrollTop);
  const threadTop = await thread.evaluate((node) => node.scrollTop);
  const footerTop = (await footer.boundingBox())!.y;
  const pageTop = await page.evaluate(() => window.scrollY);
  const overPanel = async () => {
    const point = await panel.evaluate((node) => {
      const body = node.getBoundingClientRect();
      const outer = node.closest('.question-thread')!.getBoundingClientRect();
      const top = Math.max(body.top, outer.top) + 2;
      const bottom = Math.min(body.bottom, outer.bottom) - 2;
      const x = (Math.max(body.left, outer.left) + Math.min(body.right, outer.right)) / 2;
      const y = (top + bottom) / 2;
      const hit = document.elementFromPoint(x, y);
      return {
        x,
        y,
        height: bottom - top,
        overBody: hit === node || node.contains(hit),
      };
    });
    if (point.height <= 1 || !point.overBody)
      await page.screenshot({
        path: test.info().outputPath('choice-wheel-target.png'),
      });
    expect(
      point.height,
      'A readable part of the question body must receive the wheel',
    ).toBeGreaterThan(1);
    expect(point.overBody, 'The wheel target must be unobstructed question content').toBe(true);
    await page.mouse.move(point.x, point.y);
  };

  const scrollRange = await panel.evaluate((node) => node.scrollHeight - node.clientHeight);
  if (scrollRange > 1) {
    await expect(panel).toHaveCSS('overscroll-behavior-y', 'contain');
    await overPanel();
    await page.mouse.wheel(0, 240);
    await expect.poll(bodyTop).toBeGreaterThan(0);
    const beforeUp = await bodyTop();
    await page.mouse.wheel(0, -140);
    await expect.poll(bodyTop).toBeLessThan(beforeUp);
    await contentNotCovered();
    await overPanel();
    await page.mouse.wheel(0, 10_000);
    await expect
      .poll(() => panel.evaluate((node) => node.scrollHeight - node.clientHeight - node.scrollTop))
      .toBeLessThanOrEqual(2);
    await expect
      .poll(async () => Math.abs((await thread.evaluate((node) => node.scrollTop)) - threadTop))
      .toBeLessThanOrEqual(1);
    expect(Math.abs((await footer.boundingBox())!.y - footerTop)).toBeLessThanOrEqual(1);
  } else {
    // A fitting body delegates wheel gestures to the conversation. Its outer
    // scrolling is covered by the short-review regression, without moving these
    // controls before the remaining visibility checks.
    await expect(panel).toHaveCSS('overscroll-behavior-y', 'auto');
    expect(await bodyTop()).toBe(0);
  }
  expect(await page.evaluate(() => window.scrollY)).toBe(pageTop);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
    viewport.width,
  );
  await contentNotCovered();

  // The inline status ends a compact review row, including its last wrapped line.
  const finalText = panel
    .locator(
      '.scope-selection-summary > li:last-child button small, .clarification-group-review > li:last-child p:last-child, .clarification-group-review > li:last-child ul:last-child > li:last-child',
    )
    .last();
  if (await finalText.count()) {
    const end = await finalText.evaluate((node) => {
      const box = node.getBoundingClientRect();
      const body = node.closest('.scope-selection-panel')!.getBoundingClientRect();
      const footer = node
        .closest('.scope-selection')!
        .querySelector('.scope-selection-footer')!
        .getBoundingClientRect();
      const x = (Math.max(box.left, body.left) + Math.min(box.right, body.right)) / 2;
      const y = Math.min(box.bottom, body.bottom) - 2;
      const hit = document.elementFromPoint(x, y);
      return {
        readable: hit === node || node.contains(hit),
        bottom: box.bottom,
        bodyBottom: body.bottom,
        footerTop: footer.top,
      };
    });
    expect(end.bottom, 'The last review line must be inside the body').toBeLessThanOrEqual(
      end.bodyBottom + 1,
    );
    expect(end.bottom).toBeLessThanOrEqual(end.footerTop + 1);
    expect(end.readable, 'The last review line must be readable above navigation').toBe(true);
  }
  await controlsVisible();
}
