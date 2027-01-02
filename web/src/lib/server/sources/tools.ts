import { z } from 'zod'
import { serviceFetch } from '$lib/server/service-secret'
import { getConfig } from '$lib/server/config'
import { serviceCredentialsRepository } from '$lib/server/repositories/service-credentials'
import { signedInToReadOnly } from '$lib/server/oauth/signInAccess'
import type { Source } from '$lib/server/db/schema'
import { IntegrationType, SourceType } from '$lib/types'
import type { SourceTools, ToolSignIn } from '$lib/types/source-tools'
import { approvalActionLabel } from '$lib/utils/approval-display'

// The defaults are the ones connector-manager applies to a manifest.
const actionSchema = z.object({
    name: z.string(),
    mode: z.enum(['read', 'write']).default('write'),
    // Absent when the scopes aren't known.
    required_scopes: z.array(z.string()).nullish(),
    credential_scope: z.enum(['user', 'org']).default('user'),
    source_types: z.array(z.string()).default([]),
    admin_only: z.boolean().default(false),
    hidden: z.boolean().default(false),
    origin: z.enum(['native', 'mcp']).default('native'),
})

const manifestSchema = z.object({
    display_name: z.string(),
    integration_type: z.nativeEnum(IntegrationType).default(IntegrationType.CONNECTOR),
    read_only: z.boolean().default(false),
    mcp_enabled: z.boolean().default(false),
    mcp_catalog_loaded: z.boolean().default(false),
    actions: z.array(actionSchema).default([]),
    source_capabilities: z
        .array(z.object({ source_id: z.string(), actions: z.array(actionSchema).default([]) }))
        .default([]),
    oauth: z
        .object({
            scopes: z.record(
                z.string(),
                z.object({
                    read: z.array(z.string()).default([]),
                    write: z.array(z.string()).default([]),
                }),
            ),
        })
        .nullish(),
})

const connectorsSchema = z.array(
    z.object({ source_type: z.string(), manifest: manifestSchema.nullish() }),
)

export type ToolConnector = z.infer<typeof connectorsSchema>[number]
type Manifest = z.infer<typeof manifestSchema>
type Action = z.infer<typeof actionSchema>

export type ToolSource = Pick<
    Source,
    'id' | 'name' | 'sourceType' | 'integrationType' | 'config' | 'scope'
>

export async function fetchToolConnectors(): Promise<ToolConnector[]> {
    const response = await serviceFetch(`${getConfig().services.connectorManagerUrl}/connectors`)
    if (!response.ok) {
        throw new Error(`Connector manager returned ${response.status} for the connectors`)
    }
    return connectorsSchema.parse(await response.json())
}

/** Null when Omni has no tools for this source. */
export async function getSourceTools(
    connectors: ToolConnector[],
    source: ToolSource,
    userId: string,
): Promise<SourceTools | null> {
    const manifest = connectors.find(
        (connector) =>
            connector.source_type === source.sourceType &&
            connector.manifest?.integration_type === source.integrationType,
    )?.manifest
    if (!manifest) return null

    const config = (source.config ?? {}) as Record<string, unknown>
    const actions = userActions(manifest, source, config)
    // Snowflake lists its tools per source, after an admin turns them on.
    const pending =
        (manifest.mcp_enabled && !manifest.mcp_catalog_loaded) ||
        (source.sourceType === SourceType.SNOWFLAKE &&
            config.mcp_enabled === true &&
            actions.length === 0)
    if (actions.length === 0 && !pending) return null

    const writesAllowed = !manifest.read_only && config.read_only === false
    const titles = (mode: Action['mode']) =>
        actions
            .filter((action) => action.mode === mode)
            .map((action) => toolTitle(action.name, source.sourceType))

    return {
        appName:
            source.integrationType === IntegrationType.REMOTE_MCP
                ? source.name
                : manifest.display_name,
        read: titles('read'),
        write: manifest.read_only ? [] : titles('write'),
        pending,
        writesAllowed,
        signIn: await signInFor(manifest, source, userId, actions, pending, writesAllowed),
    }
}

/** The tools that chat can offer for this source. See connector_handler.py in services/ai. */
function userActions(
    manifest: Manifest,
    source: ToolSource,
    config: Record<string, unknown>,
): Action[] {
    const own =
        manifest.source_capabilities.find((group) => group.source_id === source.id)?.actions ?? []
    const ownNames = new Set(own.map((action) => action.name))
    const origins = z
        .array(z.enum(['native', 'mcp']))
        .optional()
        .parse(config.allowed_action_origins)
    return [...own, ...manifest.actions.filter((action) => !ownNames.has(action.name))].filter(
        (action) =>
            !action.hidden &&
            !action.admin_only &&
            (action.source_types.length === 0 || action.source_types.includes(source.sourceType)) &&
            (!origins || origins.includes(action.origin)),
    )
}

async function signInFor(
    manifest: Manifest,
    source: ToolSource,
    userId: string,
    actions: Action[],
    pending: boolean,
    writesAllowed: boolean,
): Promise<ToolSignIn | null> {
    // A personal source already runs on its owner's account. Custom MCP servers have their own
    // sign-in on their settings page.
    if (source.scope === 'user' || source.integrationType === IntegrationType.REMOTE_MCP) {
        return null
    }
    const scopes = manifest.oauth?.scopes
    if (!scopes) return null
    if (Object.keys(scopes).length > 0 && !(source.sourceType in scopes)) return null
    if (!pending && actions.every((action) => action.credential_scope === 'org')) return null

    const credential = await serviceCredentialsRepository.getByUserAndSource(source.id, userId)
    const { read: readScopes = [], write: writeScopes = [] } = scopes[source.sourceType] ?? {}
    const writeOnlyScopes = writeScopes.filter((scope) => !readScopes.includes(scope))
    const params = new URLSearchParams({
        source_id: source.id,
        flow: writesAllowed ? 'user_write' : 'user_read',
    })
    const missing =
        writesAllowed && credential
            ? missingWriteScopes(actions, writeOnlyScopes, credential.config)
            : []
    const readOnly =
        writesAllowed &&
        credential !== null &&
        signedInToReadOnly(credential.config) &&
        actions.some((action) => action.mode === 'write' && action.credential_scope !== 'org')
    return {
        signedIn: credential !== null,
        account: credential?.principalEmail ?? null,
        url: `/api/oauth/start?${params}`,
        writeAccessUrl:
            readOnly || missing.length > 0
                ? `/api/oauth/start?${new URLSearchParams({
                      source_id: source.id,
                      flow: 'user_write',
                      ...(missing.length > 0 ? { required_scopes: missing.join(',') } : {}),
                  })}`
                : null,
    }
}

/**
 * Write scopes that the tools need and the user's sign-in did not give. A tool with an empty list
 * checks its scopes on each call, so it counts only when the sign-in gave no write access at all.
 */
function missingWriteScopes(
    actions: Action[],
    writeOnlyScopes: string[],
    credentialConfig: unknown,
): string[] {
    const granted = new Set(
        z.object({ granted_scopes: z.array(z.string()) }).safeParse(credentialConfig).data
            ?.granted_scopes,
    )
    const readOnly = !writeOnlyScopes.some((scope) => granted.has(scope))
    const needed = actions
        .filter((action) => action.mode === 'write')
        .flatMap(({ required_scopes: required }) =>
            required?.length === 0 && readOnly ? writeOnlyScopes : (required ?? []),
        )
    return [...new Set(needed)].filter((scope) => !granted.has(scope))
}

function toolTitle(name: string, sourceType: string): string {
    const label = approvalActionLabel(name.replace(new RegExp(`^${sourceType}_`), ''))
    return label.charAt(0).toUpperCase() + label.slice(1)
}
