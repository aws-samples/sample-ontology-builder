/**
 * The knowledge endpoints most screens call on the side (what is new lately, what a
 * change would do), answered as for a project where nothing is new and nothing breaks.
 * Test fetch stubs call this first; it answers nothing else.
 */
export function sideKnowledge(url: string, version = 1): Response | null {
  // Canonical-view fixtures also exercise compatibility with an API predating
  // the unified projection. Integrated graph tests provide their own graph response.
  if (url.includes('/knowledge/project-graph'))
    return Response.json({ detail: 'Projection route unavailable' }, { status: 404 });
  if (url.includes('/knowledge/evidence?')) {
    return Response.json({
      version,
      source_revision: 0,
      complete: true,
      definitions: [],
      total: 0,
      next: null,
      needs_review: 0,
    });
  }
  if (url.includes('/evaluations/latest?')) return Response.json(null);
  if (url.includes('/knowledge/recent')) return Response.json({ since: null, reached: [] });
  if (url.endsWith('/knowledge/impact')) {
    return Response.json({
      base_version: version,
      reached: [],
      reached_total: 0,
      questions_read: 1,
      confirmed_read: 1,
      results_compared: 0,
      results_unchecked: 0,
      counts: { same: 1, changes: 0, breaks: 0, mends: 0 },
      differing: [],
      safe: true,
      impact_token: 'impact-7-a',
    });
  }
  return null;
}

/** The knowledge as /knowledge/pages answers a project's that fits in one page: inline. */
export const knowledgePage = (body: unknown): Response =>
  Response.json({
    kind: 'knowledge',
    revision: 'r1',
    total_bytes: JSON.stringify(body).length,
    offset: 0,
    next_offset: null,
    encoding: 'json',
    data: body,
  });
