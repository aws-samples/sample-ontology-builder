import { expect, test, type Locator } from '@playwright/test';
import { showcase } from './showcase';

const NAME = 'e2e knowledge graph';
let id = '';

test.beforeEach(async ({ page, request }) => {
  id = (await (await request.post('/api/projects', { data: { name: NAME } })).json()).id;
  await showcase(page, id);
});
test.afterEach(async ({ request }) => {
  await request.delete(`/api/projects/${id}`, { data: { confirm: NAME } });
});

/** A drawn word's size on the screen: its own, times how the picture is scaled. */
const drawnSize = (word: Locator) =>
  word.evaluate(
    (el) => parseFloat(getComputedStyle(el).fontSize) * (el as SVGTextElement).getScreenCTM()!.a,
  );

/** Where a drawn thing begins and ends down the screen, by its shape alone (no outline). */
const edges = (drawn: Locator) =>
  drawn.evaluate((el) => {
    const shape = el as SVGGraphicsElement;
    const { y, height } = shape.getBBox();
    return [y, y + height].map(
      (at) => new DOMPoint(0, at).matrixTransform(shape.getScreenCTM()!).y,
    );
  });

for (const [width, height] of [
  [1440, 900],
  [390, 844],
] as const) {
  test(`the names of the graph can be read, clear of their circles, at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height });
    await page.goto(`/projects/${id}?open=knowledge`);
    const concepts = page.locator('.graph-concept');
    await expect(concepts.first()).toBeVisible();
    for (const concept of await concepts.all()) {
      const name = concept.locator('.graph-concept-label');
      expect(await drawnSize(name)).toBeGreaterThanOrEqual(10);
      const [, foot] = await edges(concept.locator('.graph-ring'));
      const [head] = await edges(name);
      expect(head).toBeGreaterThan(foot);
    }
    // How many metrics speak of it, in words.
    await expect(concepts.locator('.graph-concept-meta').first()).toHaveText(/^지표 \d+$/);
  });

  test(`what is lit is said beside the zoom controls, not over them, at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height });
    await page.goto(`/projects/${id}?open=knowledge`);
    const knowledge = page.getByRole('dialog', { name: '지식 그래프', exact: true });
    await expect(page.locator('.graph-concept').first()).toBeVisible();
    await knowledge.locator('.summary-chip').first().click();
    const said = (await knowledge.locator('.knowledge-lit').boundingBox())!;
    const controls = (await knowledge.locator('.map-controls').boundingBox())!;
    const apart = said.x + said.width <= controls.x || said.y >= controls.y + controls.height;
    expect(apart).toBe(true);
  });
}
