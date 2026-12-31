import assert from 'node:assert/strict';
import test from 'node:test';

import { SyncMode, type Document, type SyncContext } from '@getomnico/connector';
import type { LinearSyncState } from './types.js';

const AT = '2026-12-01T09:00:00.000Z';

const NOWHERE = {
  isWorkspaceLevel: false, personalUser: null, sharedWith: [], team: null, project: null, issue: null, cycle: null,
  initiative: null, release: null,
};
const ENG = { id: 'team' };
const OPS = { id: 'team-ops' };

/** Where each of the workspace's documents lives. */
const DOCUMENTS: Record<string, Record<string, unknown>> = {
  document: { project: { teams: { nodes: [ENG] } } },
  'ops-project': { project: { teams: { nodes: [OPS] } } },
  'two-teams': { project: { teams: { nodes: [ENG, OPS] } } },
  team: { team: OPS },
  issue: { issue: { team: OPS, sharedAccess: { sharedWithUsers: [{ email: 'Guest@orchard.test' }] } } },
  cycle: { cycle: { team: OPS } },
  release: { release: { pipeline: { teams: { nodes: [OPS] } } } },
  'team-initiative': { initiative: { leadTeam: OPS } },
  initiative: { initiative: { leadTeam: null } },
  workspace: { isWorkspaceLevel: true },
  personal: { personalUser: { email: 'Ana@orchard.test' }, sharedWith: [{ user: { email: 'ben@orchard.test' } }] },
  unknown: {},
  'unknown-team': { team: { id: 'hidden' } },
};

let issueCount = 1;

/** Answers the connector's queries for a workspace with two teams, ENG and OPS. */
function answer(operation: string, variables: Record<string, unknown>): Record<string, unknown> {
  const page = (...nodes: Record<string, unknown>[]) => ({
    nodes,
    pageInfo: { hasNextPage: false, hasPreviousPage: false },
  });
  const user = { id: 'user', displayName: 'Ana', email: 'Ana@orchard.test', createdAt: AT, updatedAt: AT };
  const ben = { ...user, id: 'ben', displayName: 'Ben', email: 'ben@orchard.test' };
  const team = { ...ENG, key: 'ENG', name: 'Engineering', createdAt: AT, updatedAt: AT };
  const ops = { ...OPS, key: 'OPS', name: 'Operations', createdAt: AT, updatedAt: AT };
  const inOps = Object.values(variables).includes(ops.id);
  const issue = {
    id: 'issue', identifier: 'ENG-1', title: 'Fix login', state: { id: 'state' }, team: { id: 'team' }, reactions: [],
    createdAt: AT, updatedAt: AT,
  };
  const project = { id: 'project', name: 'Launch', createdAt: AT, updatedAt: AT };
  const opsProject = { ...project, id: 'ops-project' };
  const update = {
    id: 'update', body: 'On track', project: { id: 'project' }, user: { id: 'user' }, reactions: [],
    createdAt: AT, updatedAt: AT,
  };
  const document = (id: string) => ({ id, title: 'Plan', createdAt: AT, updatedAt: AT });
  const answers: Record<string, Record<string, unknown>> = {
    viewer: { viewer: user },
    user: { user },
    workflowState: { workflowState: { id: 'state', name: 'Todo', createdAt: AT, updatedAt: AT } },
    teams: { teams: page(team, ops) },
    team: { team: inOps ? ops : team },
    team_members: { team: { members: page(inOps ? ben : user) } },
    workspaceMembers: {
      users: page(
        { email: 'Ana@orchard.test', active: true, canAccessAnyPublicTeam: true },
        { email: 'ben@orchard.test', active: true, canAccessAnyPublicTeam: true },
        { email: 'guest@orchard.test', active: true, canAccessAnyPublicTeam: false },
        { email: 'left@orchard.test', active: false, canAccessAnyPublicTeam: true },
      ),
    },
    issues: { issues: page(...Array.from({ length: issueCount }, () => issue)) },
    issue: { issue },
    issue_comments: { issue: { comments: page() } },
    issue_labels: { issue: { labels: page() } },
    projects: { projects: page(project, opsProject) },
    project: { project: variables.id === 'ops-project' ? opsProject : project },
    project_teams: { project: { teams: page(variables.id === 'ops-project' ? ops : team) } },
    project_projectUpdates: {
      project: { projectUpdates: page(variables.id === 'ops-project' ? { ...update, id: 'ops-update' } : update) },
    },
    documents: { documents: page(...Object.keys(DOCUMENTS).map(document)) },
    documentAccess: { document: { ...NOWHERE, ...DOCUMENTS[String(variables.id)] } },
  };
  const data = answers[operation];
  assert.ok(data, `unexpected query ${operation}`);
  return data;
}

// The Linear SDK keeps the fetch it finds when it loads, so this comes before the import.
globalThis.fetch = async (_url, init) => {
  const { query, variables } = JSON.parse(String(init?.body)) as { query: string; variables?: Record<string, unknown> };
  return Response.json({ data: answer(/query (\w+)/.exec(query)?.[1] ?? '', variables ?? {}) });
};
const { LinearConnector } = await import('./connector.js');

async function sync(
  sourceId: string,
  state: LinearSyncState | null = null,
): Promise<{ groups: Map<string, string[]>; documents: Document[]; checkpoints: LinearSyncState[] }> {
  const checkpoints: LinearSyncState[] = [];
  const groups = new Map<string, string[]>();
  const documents: Document[] = [];
  const ctx = {
    sourceId,
    syncMode: state ? SyncMode.INCREMENTAL : SyncMode.FULL,
    documentsScanned: 0,
    documentsEmitted: 0,
    contentStorage: { save: async () => 'content' },
    isCancelled: () => false,
    incrementScanned: async () => {},
    incrementUpdated: async () => {},
    emitGroupMembership: async (group: string, members: string[]) => void groups.set(group, members),
    emit: async (document: Document) => void documents.push(document),
    emitUpdated: async (document: Document) => void documents.push(document),
    saveCheckpoint: async (checkpoint: LinearSyncState) => void checkpoints.push(checkpoint),
    emitError: (id: string, error: string) => assert.fail(`${id}: ${error}`),
    complete: async (checkpoint: LinearSyncState) => void checkpoints.push(checkpoint),
    fail: async (error: string) => assert.fail(error),
  } as unknown as SyncContext;

  await new LinearConnector().sync({ team_keys: ['ENG'] }, { api_key: 'key' }, state, ctx);
  return { groups, documents, checkpoints };
}

test('content is shared with the people who can open it in Linear', async () => {
  for (const sourceId of ['source-1', 'source-2']) {
    const { groups, documents } = await sync(sourceId);
    const eng = `linear-team:${sourceId}:ENG`;
    const ops = `linear-team:${sourceId}:OPS`;
    const workspace = `linear-workspace:${sourceId}`;

    assert.deepEqual(Object.fromEntries(groups), {
      [eng]: ['ana@orchard.test'],
      [ops]: ['ben@orchard.test'],
      [workspace]: ['ana@orchard.test', 'ben@orchard.test'],
    });
    const only = (...names: string[]) => ({ public: false, users: [], groups: names });
    assert.deepEqual(Object.fromEntries(documents.map((d) => [d.external_id, d.permissions])), {
      'linear:issue:issue': only(eng),
      'linear:project:project': only(eng),
      'linear:project_update:update': only(eng),
      'linear:project:ops-project': only(ops),
      'linear:project_update:ops-update': only(ops),
      'linear:document:document': only(eng),
      'linear:document:ops-project': only(ops),
      'linear:document:two-teams': only(eng, ops),
      'linear:document:team': only(ops),
      'linear:document:issue': { public: false, users: ['guest@orchard.test'], groups: [ops] },
      'linear:document:cycle': only(ops),
      'linear:document:release': only(ops),
      'linear:document:team-initiative': only(ops),
      'linear:document:initiative': only(workspace),
      'linear:document:workspace': only(workspace),
      'linear:document:personal': { public: false, users: ['ana@orchard.test', 'ben@orchard.test'], groups: [] },
      'linear:document:unknown': only(),
      'linear:document:unknown-team': only(),
    });
  }
});

test('only a finished sync moves the date that the next one starts from', async () => {
  issueCount = 100;
  for (const state of [{ last_sync_at: AT }, {}]) {
    const before = new Date().toISOString();
    const { checkpoints } = await sync('source-1', state);

    const finished = checkpoints.pop()?.last_sync_at;
    assert.ok(finished && finished >= before);
    assert.deepEqual(checkpoints, [state]);
  }
});
