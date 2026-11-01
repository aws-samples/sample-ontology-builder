import { expect, test } from "@playwright/test";
import { showcase } from "./showcase";

test("background errors retain the live choice; access denial hides every old projection", async ({
  page,
}, info) => {
  const project = "conversation-refresh-preview";
  const date = "2026-11-01T09:00:00Z";
  const blank = {
    question: "",
    status: "chat",
    spec: null,
    sql: "",
    columns: [],
    rows: [],
    notes: [],
    message: "",
    clarification: null,
    knowledge_version: 12,
    elapsed_ms: {},
    scanned_bytes: 0,
  };
  const base = {
    conversation_id: "c1",
    asked_at: date,
    finished_at: date,
    error: "",
    term_answer: null,
    knowledge_added: null,
    response_language: "ko",
    remembered: [],
  };
  const result = {
    ...base,
    id: "private-result",
    question: "저장된 기록",
    status: "answered",
    answer: {
      ...blank,
      status: "answered",
      sql: "SELECT id FROM shop.orders",
      columns: ["기록"],
      rows: [["PRIVATE-BEFORE"]],
    },
  };
  const choice = {
    ...base,
    id: "current-choice",
    asked_at: "2026-11-01T09:01:00Z",
    question: "조회할 회사 범위",
    status: "needs_clarification",
    answer: {
      ...blank,
      status: "needs_clarification",
      clarification: {
        kind: "choice",
        term: "회사",
        question: "조회할 회사 범위를 선택하세요.",
        options: [
          { label: "우리 회사만", description: "", meaning: "", refers: [] },
          { label: "전체 회사", description: "", meaning: "", refers: [] },
        ],
      },
    },
  };
  let questions: object[] = [result, choice];
  let status = 200;
  let reads = 0;
  const responses: number[] = [];
  const errors: string[] = [];
  const writes: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.route("**/config.json", (route) =>
    route.fulfill({
      json: {
        auth: "dev",
        realtime: false,
        agentChat: false,
        answerStream: false,
      },
    }),
  );
  await page.route("**/api/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === `/api/projects/${project}`)
      return route.fulfill({
        json: {
          id: project,
          name: "백그라운드 조회 오류 검증",
          description: "",
          role: "viewer",
          knowledge_languages: ["ko"],
        },
      });
    if (path.endsWith("/documents"))
      return route.fulfill({ json: { documents: [] } });
    if (path.endsWith("/document-collections"))
      return route.fulfill({ json: { collections: [] } });
    if (path.endsWith("/web-sources"))
      return route.fulfill({ json: { sources: [] } });
    if (path.endsWith("/analyses"))
      return route.fulfill({ json: { analyses: [] } });
    if (path.endsWith("/knowledge/review/settings"))
      return route.fulfill({ json: { enabled: false } });
    return route.fulfill({
      status: 404,
      json: { detail: "Not used by this fixture" },
    });
  });
  await showcase(page, project);
  await page.route(
    `**/api/projects/${project}/chat/question-options`,
    (route) =>
      route.fulfill({
        json: {
          agent_chat: false,
          models: [{ id: "synthetic", label: "Test model" }],
          default_model: "synthetic",
          stop: false,
        },
      }),
  );
  await page.route(`**/api/projects/${project}/chat/conversations`, (route) =>
    route.fulfill({
      json: {
        conversations: [
          {
            id: "c1",
            title: "저장된 대화",
            created_at: date,
            updated_at: date,
          },
        ],
      },
    }),
  );
  await page.route(
    `**/api/projects/${project}/chat/conversations/c1/questions`,
    async (route) => {
      reads++;
      const responding = status;
      await route.fulfill(
        responding === 200
          ? { json: { questions } }
          : {
              status: responding,
              json: {
                detail:
                  responding === 403 ? "Access denied" : "Temporary timeout",
              },
            },
      );
      responses.push(responding);
    },
  );
  await page.route("**/*", (route) => {
    if (!["GET", "HEAD", "OPTIONS"].includes(route.request().method()))
      writes.push(route.request().method());
    return route.fallback();
  });
  await page.goto(`/projects/${project}?conversation=c1`);
  const radio = page.getByRole("radio", { name: /전체 회사/ });
  await radio.click();
  await expect(radio).toHaveAttribute("aria-checked", "true");
  await radio.evaluate((element) => {
    (window as unknown as { retainedRadio: Element }).retainedRadio = element;
  });
  await expect(page.getByText("PRIVATE-BEFORE", { exact: true })).toBeVisible();
  // Age the successfully read data without waiting or changing the application under test.
  let now = Date.now();
  const backgroundRead = async () => {
    const before = reads;
    now += 20_000;
    await page.clock.setFixedTime(now);
    await page.evaluate(() =>
      window.dispatchEvent(new Event("visibilitychange")),
    );
    await expect.poll(() => reads).toBeGreaterThan(before);
  };
  status = 504;
  await backgroundRead();
  const notice = page.getByText(
    "최신 대화를 불러오지 못했습니다. 마지막으로 확인한 내용을 표시합니다.",
  );
  await expect(notice).toBeVisible();
  await expect(radio).toHaveAttribute("aria-checked", "true");
  expect(
    await radio.evaluate(
      (element) =>
        element ===
        (window as unknown as { retainedRadio: Element }).retainedRadio,
    ),
  ).toBe(true);
  await expect(page.getByText("PRIVATE-BEFORE", { exact: true })).toBeVisible();
  await page.screenshot({
    path: info.outputPath("desktop-transient.png"),
    fullPage: true,
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(notice).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await page.screenshot({
    path: info.outputPath("mobile-transient.png"),
    fullPage: true,
  });
  status = 200;
  await page
    .getByRole("button", { name: "다시 불러오기", exact: true })
    .click();
  await expect(notice).toHaveCount(0);
  expect(
    await radio.evaluate(
      (element) =>
        element ===
        (window as unknown as { retainedRadio: Element }).retainedRadio,
    ),
  ).toBe(true);
  await expect(radio).toHaveAttribute("aria-checked", "true");
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.getByRole("button", { name: "자세히 보기", exact: true }).click();
  await expect(page.locator(".answer-desk")).toBeVisible();
  status = 403;
  await backgroundRead();
  await expect(page.getByRole("alert")).toContainText("Access denied");
  await expect(page.getByText("PRIVATE-BEFORE", { exact: true })).toHaveCount(
    0,
  );
  await expect(page.getByRole("radio")).toHaveCount(0);
  await expect(
    page.getByRole("textbox", { name: "질문", exact: true }),
  ).toBeDisabled();
  status = 504;
  const failedBefore = responses.filter((code) => code === 504).length;
  await page.getByRole("button", { name: "다시 시도", exact: true }).click();
  await expect
    .poll(() => responses.filter((code) => code === 504).length)
    .toBeGreaterThan(failedBefore);
  await expect(page.getByText("PRIVATE-BEFORE", { exact: true })).toHaveCount(
    0,
  );
  await expect(notice).toHaveCount(0);
  status = 200;
  questions = [
    { ...result, answer: { ...result.answer, rows: [["AUTHORIZED-AGAIN"]] } },
  ];
  await page.getByRole("button", { name: "다시 시도", exact: true }).click();
  await expect(
    page.getByText("AUTHORIZED-AGAIN", { exact: true }).first(),
  ).toBeVisible();
  await expect(page.getByText("PRIVATE-BEFORE", { exact: true })).toHaveCount(
    0,
  );
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});
