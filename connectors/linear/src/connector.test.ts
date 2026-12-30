import assert from 'node:assert/strict';
import test from 'node:test';

import { SyncMode, type Document, type SyncContext } from '@getomnico/connector';

const AT = '2026-12-01T09:00:00.000Z';

/** Answers the Linear SDK's queries for a workspace with one team, ENG, and one document of each kind. */
function answer(operation: string): Record<string, unknown> {
  const page = (...nodes: Record<string, unknown>[]) => ({
    nodes,
    pageInfo: { hasNextPage: false, hasPreviousPage: false },
  });
  const user = { id: 'user', displayName: 'Ana', email: 'Ana@orchard.test', createdAt: AT, updatedAt: AT };
  const team = { id: 'team', key: 'ENG', name: 'Engineering', createdAt: AT, updatedAt: AT };
  const issue = {
    id: 'issue', identifier: 'ENG-1', title: 'Fix login', state: { id: 'state' }, team: { id: 'team' }, reactions: [],
    createdAt: AT, updatedAt: AT,
  };
  const project = { id: 'project', name: 'Launch', createdAt: AT, updatedAt: AT };
  const update = {
    id: 'update', body: 'On track', project: { id: 'project' }, user: { id: 'user' }, reactions: [],
    createdAt: AT, updatedAt: AT,
  };
  const document = { id: 'document', title: 'Plan', project: { id: 'project' }, createdAt: AT, updatedAt: AT };
  const answers: Record<string, Record<string, unknown>> = {
    viewer: { viewer: user },
    user: { user },
    workflowState: { workflowState: { id: 'state', name: 'Todo', createdAt: AT, updatedAt: AT } },
    teams: { teams: page(team) },
    team: { team },
    team_members: { team: { members: page(user) } },
    issues: { issues: page(issue) },
    issue: { issue },
    issue_comments: { issue: { comments: page() } },
    issue_labels: { issue: { labels: page() } },
    projects: { projects: page(project) },
    project: { project },
    project_teams: { project: { teams: page(team) } },
    project_projectUpdates: { project: { projectUpdates: page(update) } },
    documents: { documents: page(document) },
  };
  const data = answers[operation];
  assert.ok(data, `unexpected query ${operation}`);
  return data;
}

// The Linear SDK keeps the fetch it finds when it loads, so this comes before the import.
globalThis.fetch = async (_url, init) => {
  const { query } = JSON.parse(String(init?.body)) as { query: string };
  return Response.json({ data: answer(/query (\w+)/.exec(query)?.[1] ?? '') });
};
const { LinearConnector } = await import('./connector.js');

async function sync(sourceId: string): Promise<{ groups: Map<string, string[]>; documents: Document[] }> {
  const groups = new Map<string, string[]>();
  const documents: Document[] = [];
  const ctx = {
    sourceId,
    syncMode: SyncMode.FULL,
    documentsScanned: 0,
    documentsEmitted: 0,
    contentStorage: { save: async () => 'content' },
    isCancelled: () => false,
    incrementScanned: async () => {},
    incrementUpdated: async () => {},
    emitGroupMembership: async (group: string, members: string[]) => void groups.set(group, members),
    emit: async (document: Document) => void documents.push(document),
    emitError: (id: string, error: string) => assert.fail(`${id}: ${error}`),
    complete: async () => {},
    fail: async (error: string) => assert.fail(error),
  } as unknown as SyncContext;

  await new LinearConnector().sync({}, { api_key: 'key' }, null, ctx);
  return { groups, documents };
}

test('documents are shared with the team group of their own source', async () => {
  for (const sourceId of ['source-1', 'source-2']) {
    const { groups, documents } = await sync(sourceId);
    const group = `linear-team:${sourceId}:ENG`;

    assert.deepEqual([...groups], [[group, ['ana@orchard.test']]]);
    assert.deepEqual(
      documents.map((document) => document.external_id),
      ['linear:issue:issue', 'linear:project:project', 'linear:project_update:update', 'linear:document:document'],
    );
    for (const document of documents) {
      assert.deepEqual(document.permissions, { public: false, users: [], groups: [group] }, document.external_id);
    }
  }
});
