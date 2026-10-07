import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page } from '@playwright/test';

// The landing before signing in, over a Cognito configuration whose sign-in is a stand-in:
// shown first, never a redirect unasked; its button goes to the hosted sign-in with the
// link that was opened kept, and to the projects from a page only reloaded; its field of
// joined points drawn; the same in each language, and read by axe.
// LANDING_SHOTS=dir keeps a picture of it in each language there.

const AUTHORITY = 'https://cognito-idp.ap-northeast-2.amazonaws.com/pool';
const SIGN_IN = 'https://sign-in.example';

async function signedOut(page: Page) {
  await page.route('**/config.json', (r) =>
    r.fulfill({
      json: {
        auth: 'cognito',
        region: 'ap-northeast-2',
        userPoolId: 'pool',
        clientId: 'client-1',
        cognitoDomain: SIGN_IN,
      },
    }),
  );
  await page.route(`${AUTHORITY}/.well-known/openid-configuration`, (r) =>
    r.fulfill({
      json: {
        issuer: AUTHORITY,
        authorization_endpoint: `${SIGN_IN}/oauth2/authorize`,
        token_endpoint: `${SIGN_IN}/oauth2/token`,
        jwks_uri: `${AUTHORITY}/.well-known/jwks.json`,
        response_types_supported: ['code'],
      },
    }),
  );
}

test('signed out, the landing comes first and its button keeps where the visitor was going', async ({
  page,
}) => {
  await signedOut(page);
  let authorize: URL | null = null;
  await page.route(`${SIGN_IN}/oauth2/authorize**`, (r) => {
    authorize = new URL(r.request().url());
    return r.fulfill({ body: '<p>hosted sign-in</p>', contentType: 'text/html' });
  });
  await page.goto('/projects/p1?open=knowledge');
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(
    '데이터를 지식으로, 질문을 답으로',
  );
  // Not sent anywhere unasked.
  await page.waitForTimeout(800);
  expect(authorize).toBeNull();
  expect(new URL(page.url()).pathname).toBe('/projects/p1');

  await page.getByRole('button', { name: /로그인하고 시작하기/ }).click();
  await expect(page.getByText('hosted sign-in')).toBeVisible();
  expect(authorize!.searchParams.get('client_id')).toBe('client-1');
  expect(authorize!.searchParams.get('lang')).toBe('ko');
  // What it keeps for the way back (this tab's sessionStorage): the address it began at.
  const state = authorize!.searchParams.get('state')!;
  await page.goto('/');
  const kept = await page.evaluate((key) => sessionStorage.getItem(`oidc.${key}`), state);
  expect(JSON.parse(kept!).data.returnTo).toBe('/projects/p1?open=knowledge');
});

test('a page come back to by reloading signs in to the projects, not to where it was', async ({
  page,
}) => {
  await signedOut(page);
  let authorize: URL | null = null;
  await page.route(`${SIGN_IN}/oauth2/authorize**`, (r) => {
    authorize = new URL(r.request().url());
    return r.fulfill({ body: '<p>hosted sign-in</p>', contentType: 'text/html' });
  });
  await page.goto('/projects/p1?open=knowledge');
  await page.reload();
  await page.getByRole('button', { name: /로그인하고 시작하기/ }).click();
  await expect(page.getByText('hosted sign-in')).toBeVisible();
  const state = authorize!.searchParams.get('state')!;
  await page.goto('/');
  const kept = await page.evaluate((key) => sessionStorage.getItem(`oidc.${key}`), state);
  expect(JSON.parse(kept!).data.returnTo).toBe('/');
});

test('behind the landing, a field of joined points is drawn, and drawn still for less motion', async ({
  page,
}) => {
  await signedOut(page);
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/');
  const field = page.locator('canvas.line-field');
  await expect(field).toHaveAttribute('aria-hidden', 'true');
  // Something drawn on it: the still frame has lines and points, not an empty canvas.
  await expect
    .poll(() =>
      field.evaluate((c: HTMLCanvasElement) => {
        const data = c.getContext('2d')!.getImageData(0, 0, c.width, c.height).data;
        let lit = 0;
        for (let i = 3; i < data.length; i += 4) if (data[i] > 0) lit++;
        return lit;
      }),
    )
    .toBeGreaterThan(1000);
});

test('the landing reads the same in each language, and axe finds nothing', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await signedOut(page);
  const shots = process.env.LANDING_SHOTS;
  for (const [lang, title] of [
    ['ko', '데이터를 지식으로, 질문을 답으로'],
    ['en', 'Data into knowledge, questions into answers'],
    ['ja', 'データを知識に、質問を答えに'],
  ]) {
    await page.goto('/');
    await page.getByRole('combobox').selectOption(lang);
    await expect(page.getByRole('heading', { level: 1 })).toHaveText(title);
    if (shots) {
      await page.waitForTimeout(1600);
      await page.screenshot({ path: `${shots}/landing-${lang}.png` });
    }
  }
  const found = await new AxeBuilder({ page }).analyze();
  expect(found.violations.map((v) => v.id)).toEqual([]);
});
