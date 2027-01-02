import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { http, HttpResponse } from 'msw';
import { setupServer } from 'msw/node';
import { SdkClient } from '../src/client.js';
import { SyncContext } from '../src/context.js';
import { SdkClientError } from '../src/errors.js';
import { SyncMode, type Document } from '../src/models.js';

const BASE_URL = 'http://test-cm:8080';
const RUN_URL = `${BASE_URL}/sdk/sync/run-1`;
const PAGE = 1_000;
const server = setupServer();

beforeAll(() => {
  vi.stubEnv('CONNECTOR_MANAGER_URL', BASE_URL);
  vi.stubEnv('CONNECTOR_SECRET', 'test.connector-secret-0123456789abcdef');
  server.listen({ onUnhandledRequest: 'error' });
});
afterEach(() => server.resetHandlers());
afterAll(() => {
  vi.unstubAllEnvs();
  server.close();
});

const names = (first: number, end: number): string[] =>
  Array.from({ length: end - first }, (_, i) => `doc/${String(first + i).padStart(5, '0')}&x`);

const document = (external_id: string): Document => ({
  external_id,
  title: 'Title',
  content_id: 'content',
});

function startManager(documents: number, decision: string) {
  const manager = {
    calls: [] as string[],
    unseen: [] as string[],
    largestRequest: 0,
    waiting: false,
    decided: null as unknown,
    onRemove: () => {},
  };
  const page = (ids: string[]) =>
    HttpResponse.json({ document_ids: ids.slice(0, PAGE), done: ids.length < PAGE });
  server.use(
    http.post(`${BASE_URL}/sdk/events/batch`, () => HttpResponse.json({ status: 'ok' })),
    http.get(`${RUN_URL}/documents`, ({ request }) => {
      manager.calls.push('list');
      const after = new URL(request.url).searchParams.get('after');
      return page(names(0, documents).filter((id) => after === null || id > after));
    }),
    http.post(`${RUN_URL}/unseen`, async ({ request }) => {
      manager.calls.push('unseen');
      const { document_ids } = (await request.json()) as { document_ids: string[] };
      manager.largestRequest = Math.max(manager.largestRequest, document_ids.length);
      manager.unseen.push(...document_ids);
      return HttpResponse.json({ status: 'ok' });
    }),
    http.post(`${RUN_URL}/unseen/decide`, async ({ request }) => {
      manager.calls.push('decide');
      manager.decided = await request.json();
      return HttpResponse.json({ decision, waiting: manager.waiting });
    }),
    http.post(`${RUN_URL}/unseen/remove`, () => {
      manager.calls.push('remove');
      manager.onRemove();
      const response = page(manager.unseen);
      manager.unseen = manager.unseen.slice(PAGE);
      return response;
    })
  );
  return manager;
}

const context = (mode = SyncMode.FULL, isResume = false): SyncContext =>
  new SyncContext(SdkClient.fromEnv(), 'run-1', 'source-1', {}, mode, 0, 0, { isResume });

describe('removeUnseen', () => {
  it('removes only what was neither seen nor deleted', async () => {
    const manager = startManager(4_000, 'remove');
    const ctx = context(SyncMode.INCREMENTAL);
    const ids = names(0, 4_000);
    await ctx.emit(document(ids[0]));
    await ctx.emitUpdated(document(ids[1]));
    await ctx.emitDeleted(ids[2]);
    ctx.markSeen(ids.slice(3, 1_500));

    expect(await ctx.removeUnseen()).toEqual({ removed: ids.slice(1_500), complete: true });
    expect(manager.largestRequest).toBe(1_000);
    expect(manager.decided).toEqual({ seen: 1_499, unseen: 2_500 });
  });

  it('removes nothing when the manager says wait', async () => {
    const manager = startManager(10, 'wait');
    expect(await context().removeUnseen()).toEqual({ removed: [], complete: false });
    expect(manager.calls).toEqual(['list', 'unseen', 'decide']);
  });

  it.each([
    ['resumed', SyncMode.FULL, true, false],
    ['cancelled', SyncMode.FULL, false, true],
    ['realtime', SyncMode.REALTIME, false, false],
  ])('asks for nothing in a %s sync', async (_, mode, isResume, cancelled) => {
    const manager = startManager(10, 'remove');
    const ctx = context(mode, isResume);
    ctx.markSeen(names(0, 1));
    if (cancelled) ctx._setCancelled();
    expect(await ctx.removeUnseen()).toEqual({ removed: [], complete: false });
    expect(manager.calls).toEqual([]);
  });

  it('stops when the sync is cancelled and returns what was removed', async () => {
    const manager = startManager(3_000, 'remove');
    const ctx = context();
    ctx.markSeen(['another']);
    manager.onRemove = () => ctx._setCancelled();
    expect(await ctx.removeUnseen()).toEqual({ removed: names(0, 1_000), complete: false });
  });

  it('is not complete while documents wait', async () => {
    const manager = startManager(10, 'remove');
    manager.waiting = true;
    expect(await context().removeUnseen()).toEqual({ removed: names(0, 10), complete: false });
  });

  it('removes nothing when the manager is too old', async () => {
    server.use(http.get(`${RUN_URL}/documents`, () => new HttpResponse(null, { status: 404 })));
    expect(await context().removeUnseen()).toEqual({ removed: [], complete: false });
  });

  it.each([404, 500])('fails when the manager answers %s with an error', async (status) => {
    server.use(
      http.get(`${RUN_URL}/documents`, () =>
        HttpResponse.json({ error: 'Sync run not found: run-1' }, { status })
      )
    );
    await expect(context().removeUnseen()).rejects.toThrow(SdkClientError);
  });
});
