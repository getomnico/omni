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

    it('asks for write access when a tool checks its own scopes and the sign-in only reads', async () => {
        const connectors = connector({
            actions: [action('workspace_call', { mode: 'write', required_scopes: [] })],
            oauth: {
                scopes: { clickup: { read: ['read'], write: ['read', 'docs', 'sheets'] } },
            },
        })
        const writeAccessUrl = async (granted: string[]) => {
            getByUserAndSource.mockResolvedValue({
                principalEmail: null,
                config: { granted_scopes: granted },
            })
            const tools = await getSourceTools(connectors, source({ read_only: false }), 'user-1')
            return tools?.signIn?.writeAccessUrl
        }

        expect(await writeAccessUrl(['read'])).toContain('required_scopes=docs%2Csheets')
        expect(await writeAccessUrl(['read', 'docs'])).toBeNull()
    })

    it('asks for write access after a read sign-in when the app has no separate scope for it', async () => {
        const connectors = connector({
            actions: [action('create_issue', { mode: 'write' })],
            oauth: { scopes: { clickup: { read: ['api'], write: ['api'] } } },
        })
        const signIn = async (config: Record<string, unknown>) => {
            getByUserAndSource.mockResolvedValue({ principalEmail: null, config })
            return (await getSourceTools(connectors, source({ read_only: false }), 'user-1'))
                ?.signIn
        }

        expect((await signIn({ access: 'read', granted_scopes: ['api'] }))?.writeAccessUrl).toBe(
            '/api/oauth/start?source_id=source-1&flow=user_write',
        )
        expect(
            (await signIn({ access: 'write', granted_scopes: ['api'] }))?.writeAccessUrl,
        ).toBeNull()
        expect((await signIn({ granted_scopes: ['api'] }))?.writeAccessUrl).toBeNull()
    })

    it.each([
        ['the source is read only', { read_only: true }, ['read', 'docs']],
        ['the source has no write scopes of its own', { read_only: false }, ['read']],
    ])('does not ask for write access when %s', async (_, config, write) => {
        getByUserAndSource.mockResolvedValue({
            principalEmail: null,
            config: { granted_scopes: ['read'] },
        })

        const tools = await getSourceTools(
            connector({
                actions: [action('workspace_call', { mode: 'write', required_scopes: [] })],
                oauth: { scopes: { clickup: { read: ['read'], write } } },
            }),
            source(config),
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
