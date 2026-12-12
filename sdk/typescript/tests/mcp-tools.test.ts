import { describe, it, expect } from 'vitest';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { McpAdapter, type StdioMcpServer } from '../src/mcp-adapter.js';
import { mcpToolMode, type McpToolPolicy } from '../src/mcp-tool-policy.js';
import { Connector } from '../src/connector.js';
import type { Source } from '../src/models.js';

const FIXTURE = join(
  dirname(fileURLToPath(import.meta.url)),
  'fixtures',
  'test-mcp-server.mjs'
);
const STDIO_SERVER: StdioMcpServer = {
  transport: 'stdio',
  command: process.execPath,
  args: [FIXTURE],
};
const ENV = { TEST_MODE: '1' };

async function curated(policy: McpToolPolicy): Promise<Record<string, string>> {
  const adapter = new McpAdapter(STDIO_SERVER, policy);
  const actions = await adapter.getActionDefinitions(ENV);
  return Object.fromEntries(actions.map((action) => [action.name, action.mode]));
}

describe('MCP tool curation', () => {
  it('hides destructive tools by default and keeps hint-based modes', async () => {
    expect(await curated({})).toEqual({ greet: 'read', add: 'write', ping: 'read' });
  });

  it('hides listed tools', async () => {
    expect(Object.keys(await curated({ hiddenTools: ['add'] })).sort()).toEqual([
      'greet',
      'ping',
    ]);
  });

  it('limits tools to the allowlist, which also allows destructive tools', async () => {
    expect(await curated({ allowedTools: ['greet', 'wipe'] })).toEqual({
      greet: 'read',
      wipe: 'write',
    });
  });

  it('allows destructive tools named explicitly', async () => {
    expect((await curated({ allowedDestructiveTools: ['wipe'] })).wipe).toBe('write');
  });

  it('applies mode overrides', async () => {
    const modes = await curated({ modeOverrides: { add: 'read', greet: 'write' } });
    expect(modes.add).toBe('read');
    expect(modes.greet).toBe('write');
  });

  it('never treats a read-only tool as destructive', () => {
    expect(mcpToolMode({}, 'odd', { readOnlyHint: true, destructiveHint: true })).toBe(
      'read'
    );
  });

  it('hidden wins over the allowlist', () => {
    expect(mcpToolMode({ allowedTools: ['add'], hiddenTools: ['add'] }, 'add', {})).toBe(
      null
    );
  });
});

class CuratedConnector extends Connector {
  readonly name = 'mcp-test-stdio';
  readonly version = '0.1.0';
  readonly sourceTypes = ['mcp_test'];
  envSeen: Record<string, unknown>[] = [];

  get mcpServer(): StdioMcpServer {
    return STDIO_SERVER;
  }

  prepareMcpEnv(credentials: Record<string, unknown>): Record<string, string> {
    this.envSeen.push(credentials);
    return ENV;
  }

  validateMcpAction(
    _action: string,
    params: Record<string, unknown>,
    _source: Source | undefined
  ): void {
    if (params.name === 'forbidden') {
      throw new Error('name is outside this source');
    }
  }

  async sync(): Promise<void> {}
}

describe('Connector MCP dispatch', () => {
  it('runs the tool with the request credential', async () => {
    const connector = new CuratedConnector();
    const credentials = { credentials: { access_token: 'user-token' } };
    const result = await connector.executeAction('greet', { name: 'Omni' }, credentials);
    expect(result.status).toBe(200);
    expect(connector.envSeen).toContainEqual(credentials);
  });

  it('refuses a call the validation hook rejects', async () => {
    const connector = new CuratedConnector();
    const result = await connector.executeAction('greet', { name: 'forbidden' }, {});
    expect(result.status).toBe(400);
    expect(JSON.parse(await result.text()).error).toBe('name is outside this source');
  });

  it('does not dispatch a destructive tool the policy hides', async () => {
    const connector = new CuratedConnector();
    const result = await connector.executeAction('wipe', {}, {});
    expect(result.status).toBe(404);
  });
});
