import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page } from '@playwright/test';

// The landing before signing in, over a Cognito configuration whose sign-in is a stand-in:
// shown first, never a redirect unasked; its button goes to the hosted sign-in and
// restores a safe app address, falling back to the project list for external addresses; its field of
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

test('signed out, the landing comes first and its button remembers the open project', async ({
  page,
}) => {
  await signedOut(page);
  let authorize: URL | null = null;
  await page.route(`${SIGN_IN}/oauth2/authorize**`, (r) => {
    authorize = new URL(r.request().url());
    return r.fulfill({ body: '<p>hosted sign-in</p>', contentType: 'text/html' });
  });
  const address = '/projects/p1?open=knowledge#ask';
  await page.goto(address);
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
  // The tab keeps the complete app address, including the open panel and fragment.
  const state = authorize!.searchParams.get('state')!;
  await page.goto('/');
  const kept = await page.evaluate((key) => sessionStorage.getItem(`oidc.${key}`), state);
  expect(JSON.parse(kept!).data.returnTo).toBe(address);
});

test('reloading before signing in preserves the open project, query and fragment', async ({
  page,
}) => {
  await signedOut(page);
  let authorize: URL | null = null;
  await page.route(`${SIGN_IN}/oauth2/authorize**`, (r) => {
    authorize = new URL(r.request().url());
    return r.fulfill({ body: '<p>hosted sign-in</p>', contentType: 'text/html' });
  });
  const address = '/projects/p1?open=knowledge#ask';
  await page.goto(address);
  await page.reload();
  await page.getByRole('button', { name: /로그인하고 시작하기/ }).click();
  await expect(page.getByText('hosted sign-in')).toBeVisible();
  const state = authorize!.searchParams.get('state')!;
  await page.goto('/');
  const kept = await page.evaluate((key) => sessionStorage.getItem(`oidc.${key}`), state);
  expect(JSON.parse(kept!).data.returnTo).toBe(address);
});

async function hostedCallback(page: Page, returnTo: string) {
  await signedOut(page);
  let authorize: URL | null = null;
  await page.route(`${SIGN_IN}/oauth2/authorize**`, (r) => {
    authorize = new URL(r.request().url());
    return r.fulfill({ body: '<p>hosted sign-in</p>', contentType: 'text/html' });
  });
  // Only local fixtures supply the identity and project. No identity provider is called.
  await page.route(`${SIGN_IN}/oauth2/token`, (r) => {
    const claims = {
      sub: 'test-reader',
      email: 'reader@example.com',
      iss: AUTHORITY,
      aud: 'client-1',
      exp: Math.floor(Date.now() / 1000) + 3600,
      nonce: authorize?.searchParams.get('nonce') ?? undefined,
    };
    const encode = (value: unknown) => Buffer.from(JSON.stringify(value)).toString('base64url');
    return r.fulfill({
      json: {
        id_token: `${encode({ alg: 'none' })}.${encode(claims)}.`,
        access_token: 'test-access-token',
        token_type: 'Bearer',
        expires_in: 3600,
        scope: 'openid email profile',
      },
    });
  });
  await page.route('**/api/projects', (r) =>
    r.fulfill({
      json: {
        projects: [
          {
            id: 'p1',
            name: '목록에 있는 프로젝트',
            description: '로그인 후 직접 열 수 있습니다.',
            created_at: '2026-01-01T00:00:00Z',
            updated_at: '2026-01-01T00:00:00Z',
            knowledge_languages: ['ko'],
            role: 'viewer',
          },
        ],
      },
    }),
  );
  await page.route('**/api/projects/p1', (r) =>
    r.fulfill({
      json: {
        id: 'p1',
        name: '목록에 있는 프로젝트',
        description: '로그인 후 직접 열 수 있습니다.',
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-01T00:00:00Z',
        knowledge_languages: ['ko'],
        role: 'viewer',
      },
    }),
  );
  await page.goto('/projects/p1?open=knowledge#ask');
  await page.getByRole('button', { name: /로그인하고 시작하기/ }).click();
  await expect(page.getByText('hosted sign-in')).toBeVisible();
  const state = authorize!.searchParams.get('state')!;
  await page.goto('/');
  await page.evaluate(
    ({ key, returnTo }) => {
      const storedKey = `oidc.${key}`;
      const kept = JSON.parse(sessionStorage.getItem(storedKey)!);
      kept.data = { returnTo };
      sessionStorage.setItem(storedKey, JSON.stringify(kept));
    },
    { key: state, returnTo },
  );
  await page.goto(`/?code=fixture-code&state=${state}#old-project`);
}

test('a hosted sign-in callback restores the project, query and fragment', async ({ page }) => {
  const address = '/projects/p1?open=knowledge#ask';
  await hostedCallback(page, address);
  await expect(page).toHaveURL(new URL(address, page.url()).href);
  // The project's name heads its knowledge card (the sidebar's back link names no project).
  await expect(page.locator('aside.conversation-sidebar .deck-card-title strong')).toContainText(
    '목록에 있는 프로젝트',
  );
  await expect(page.locator('.project-canvas')).toBeVisible();
});

test('a hosted sign-in callback rejects an external saved address and opens the project list', async ({
  page,
}) => {
  let externalRequests = 0;
  await page.route('https://other.example/**', (route) => {
    externalRequests++;
    return route.abort();
  });
  await hostedCallback(page, 'https://other.example/projects/p1');
  await expect(page).toHaveURL(new URL('/', page.url()).href);
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(
    '지식을 연결하고, 답을 발견하세요.',
  );
  await expect(
    page.getByRole('link', { name: '목록에 있는 프로젝트 프로젝트 열기' }),
  ).toBeVisible();
  expect(externalRequests).toBe(0);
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
