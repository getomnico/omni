import { beforeEach, describe, expect, it, vi } from 'vitest'

const getByUserAndSource = vi.fn()
vi.mock('$lib/server/repositories/service-credentials', () => ({
    serviceCredentialsRepository: {
        getByUserAndSource: (...args: unknown[]) => getByUserAndSource(...args),
    },
}))
vi.mock('$lib/server/config', () => ({ getConfig: () => ({}) }))

import { getSourceTools, type ToolConnector, type ToolSource } from './tools'
import { IntegrationType } from '$lib/types'

type Action = NonNullable<ToolConnector['manifest']>['actions'][number]

function action(name: string, fields: Partial<Action> = {}): Action {
    return {
        name,
        mode: 'read',
        credential_scope: 'user',
        source_types: [],
        admin_only: false,
        hidden: false,
        origin: 'native',
        ...fields,
    }
}

function connector(fields: Partial<NonNullable<ToolConnector['manifest']>> = {}): ToolConnector[] {
    return [
        {
            source_type: 'clickup',
            manifest: {
                display_name: 'ClickUp',
                integration_type: IntegrationType.CONNECTOR,
                read_only: false,
                mcp_enabled: false,
                mcp_catalog_loaded: false,
                actions: [],
                source_capabilities: [],
                oauth: { scopes: { clickup: { read: ['read'], write: ['read', 'write'] } } },
                ...fields,
            },
        },
    ]
}

function source(config: Record<string, unknown> = {}): ToolSource {
    return {
        id: 'source-1',
        name: 'ClickUp',
        sourceType: 'clickup',
        integrationType: IntegrationType.CONNECTOR,
        config,
        scope: 'org',
    }
}

const actions = [
    action('clickup_get_task'),
    action('create_task', { mode: 'write', required_scopes: ['write'] }),
    action('search_spaces', { admin_only: true }),
    action('validate_credentials', { hidden: true }),
    action('other_source_only', { source_types: ['other'] }),
]

describe('getSourceTools', () => {
    beforeEach(() => getByUserAndSource.mockReset().mockResolvedValue(null))

    it('lists only the tools that users can call, by what they do', async () => {
        const tools = await getSourceTools(connector({ actions }), source(), 'user-1')

        expect(tools?.read).toEqual(['Get task'])
        expect(tools?.write).toEqual(['Create task'])
        expect(tools?.writesAllowed).toBe(false)
        expect(tools?.signIn).toMatchObject({ signedIn: false })
        expect(tools?.signIn?.url).toContain('flow=user_read')
    })

    it('asks for write access when the user signed in to read only', async () => {
        getByUserAndSource.mockResolvedValue({
            principalEmail: 'user@example.com',
            config: { granted_scopes: ['read'] },
        })

        const tools = await getSourceTools(
            connector({ actions }),
            source({ read_only: false }),
            'user-1',
        )

        expect(tools?.signIn?.account).toBe('user@example.com')
        expect(tools?.signIn?.writeAccessUrl).toContain('flow=user_write&required_scopes=write')
    })

    it('treats a sign-in with no recorded scopes as read only', async () => {
        getByUserAndSource.mockResolvedValue({ principalEmail: null, config: {} })

        const tools = await getSourceTools(
            connector({ actions }),
            source({ read_only: false }),
            'user-1',
        )

        expect(tools?.signIn?.writeAccessUrl).toContain('required_scopes=write')
    })

    it('does not guess about write access when a tool lists no scopes', async () => {
        getByUserAndSource.mockResolvedValue({
            principalEmail: null,
            config: { granted_scopes: ['read'] },
        })

        const tools = await getSourceTools(
            connector({ actions: [action('create_task', { mode: 'write' })] }),
            source({ read_only: false }),
            'user-1',
        )

        expect(tools?.signIn?.writeAccessUrl).toBeNull()
    })

    it('has no sign-in when every tool runs on the organization credential', async () => {
        const tools = await getSourceTools(
            connector({ actions: [action('export_report', { credential_scope: 'org' })] }),
            source(),
            'user-1',
        )

        expect(tools?.signIn).toBeNull()
    })

    it('returns nothing for a source without tools', async () => {
        expect(await getSourceTools(connector(), source(), 'user-1')).toBeNull()
    })
})
