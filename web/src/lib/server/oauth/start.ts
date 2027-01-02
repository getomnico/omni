import { error } from '@sveltejs/kit'
import { getSourceById } from '$lib/server/db/sources'
import { toolApprovalRepository } from '$lib/server/db/tool-approvals'
import { IntegrationType, SourceType } from '$lib/types'
import { individualConnectBlock } from '$lib/connector-setup'
import { askAdminToAddOAuthApp, registrationFailedMessage } from '$lib/oauth/app-message'
import { loadConnectorSetupForSourceType } from '$lib/server/connector-setup'
import { sourcesRepository } from '$lib/server/repositories/sources'
import {
    generateAuthUrl,
    generateAuthUrlForOrgSource,
    generateAuthUrlForUserRead,
    generateAuthUrlForUserWrite,
    isProviderConfigured,
    getOAuthConfigForSource,
    getOAuthManifestForSourceType,
    savedProvider,
    SOURCE_BINDING_CONFIG_KEY,
    type OAuthAuthorization,
    registersWithoutAdmin,
    type OAuthManifestConfig,
} from '$lib/server/oauth/connectorOAuth'

function notConfiguredMessage(config: OAuthManifestConfig, displayName: string): string {
    return registersWithoutAdmin(config)
        ? registrationFailedMessage(displayName)
        : askAdminToAddOAuthApp(displayName)
}

export interface OAuthStartUser {
    id: string
    role: string
    email: string
}

function isSalesforceNoSyncSource(source: { sourceType: string; config: unknown }): boolean {
    return (
        source.sourceType === SourceType.SALESFORCE &&
        typeof source.config === 'object' &&
        source.config !== null &&
        !Array.isArray(source.config) &&
        (source.config as Record<string, unknown>).sync_enabled === false
    )
}

/// "Allow write tools", which an admin turns on for the source.
function allowsWriteTools(source: { config: unknown }): boolean {
    return (source.config as { read_only?: unknown } | null)?.read_only === false
}

function hasSourceBinding(config: unknown): boolean {
    if (typeof config !== 'object' || config === null || Array.isArray(config)) return false
    const binding = (config as Record<string, unknown>)[SOURCE_BINDING_CONFIG_KEY]
    return (
        typeof binding === 'object' &&
        binding !== null &&
        !Array.isArray(binding) &&
        Object.keys(binding).length > 0 &&
        Object.entries(binding).every(
            ([key, value]) => key.length > 0 && typeof value === 'string' && value.length > 0,
        )
    )
}

/// Checks a connector OAuth start request for `user` and creates its OAuth state.
/// Flows are disambiguated by params:
///   source_types=google_drive,gmail          → connect_source flow
///   source_id=01J...&flow=org_source         → admin org-source credential flow
///   source_id=01J...&flow=user_read          → per-user read/action credential flow
///   source_id=01J...&flow=user_write         → per-user read/write action credential flow
/// Optional `return_to` is preserved through the callback for UI return links.
/// Throws an HTTP error when the request is not allowed; otherwise returns a function
/// that creates the OAuth state and authorization URL.
export async function checkConnectorOAuthStart(
    params: URLSearchParams,
    user: OAuthStartUser,
): Promise<() => Promise<OAuthAuthorization>> {
    const sourceId = params.get('source_id')
    const requestedFlow = params.get('flow') ?? 'user_write'
    const sourceTypesParam = params.get('source_types')
    const returnTo = params.get('return_to') ?? undefined
    const approvalId = params.get('approval_id') ?? undefined
    const approvalChatId = params.get('chat_id') ?? undefined
    const requiredScopes = (params.get('required_scopes') ?? '')
        .split(',')
        .map((scope) => scope.trim())
        .filter(Boolean)

    if (sourceId) {
        if (
            requestedFlow !== 'org_source' &&
            requestedFlow !== 'user_read' &&
            requestedFlow !== 'user_write'
        ) {
            throw error(400, 'flow must be org_source, user_read, or user_write')
        }

        const source = await getSourceById(sourceId)
        if (!source || source.isDeleted) throw error(404, 'Source not found')
        if (
            isSalesforceNoSyncSource(source) &&
            !hasSourceBinding(source.config) &&
            user.role !== 'admin'
        ) {
            throw error(
                403,
                'An administrator must authorize and bind this Salesforce source first',
            )
        }
        if (source.scope === 'user') {
            if (requestedFlow === 'org_source') {
                throw error(400, 'org_source OAuth is only valid for org-wide sources')
            }
            if (source.createdBy !== user.id) {
                throw error(403, "Cannot attach OAuth credentials to another user's source")
            }
        } else if (source.scope !== 'org') {
            throw error(400, `Unsupported source scope: ${source.scope}`)
        }

        const config = await getOAuthConfigForSource(source)
        if (!config) {
            throw error(501, `OAuth is not implemented for source_type=${source.sourceType} yet.`)
        }
        // While an admin keeps the write tools off, a sign-in has no use for write access. Some
        // connectors name write scopes only, so there is nothing else to ask for.
        const canAskToRead =
            source.integrationType === IntegrationType.REMOTE_MCP ||
            (config.scopes[source.sourceType]?.read.length ?? 0) > 0
        const flow =
            requestedFlow === 'user_write' && !allowsWriteTools(source) && canAskToRead
                ? 'user_read'
                : requestedFlow
        if (flow === 'org_source' && config.supports_org_oauth === false) {
            throw error(400, 'This connector does not support OAuth for org sources')
        }
        if (!(await isProviderConfigured(config.provider, config))) {
            const { info } = await loadConnectorSetupForSourceType(source.sourceType)
            throw error(412, notConfiguredMessage(config, info?.name ?? source.name))
        }

        if (approvalId || approvalChatId) {
            if (!approvalId || !approvalChatId) {
                throw error(400, 'approval_id and chat_id must be provided together')
            }
            if (flow === 'org_source') {
                throw error(400, "OAuth approval requires a user's own sign-in")
            }
            const approval = await toolApprovalRepository.getPendingOAuthForUserAndSource(
                approvalId,
                user.id,
                approvalChatId,
                sourceId,
                source.sourceType,
                savedProvider(config),
            )
            if (!approval) throw error(400, 'Invalid OAuth approval')
        }

        if (flow === 'org_source') {
            if (user.role !== 'admin') {
                throw error(403, 'Admin access required')
            }
            return () =>
                generateAuthUrlForOrgSource({
                    sourceId,
                    sourceType: source.sourceType,
                    userId: user.id,
                    source,
                    returnTo,
                })
        }

        const generator =
            flow === 'user_read' ? generateAuthUrlForUserRead : generateAuthUrlForUserWrite
        return () =>
            generator({
                sourceId,
                sourceType: source.sourceType,
                source,
                userId: user.id,
                returnTo,
                approvalId,
                approvalChatId,
                requiredScopes,
            })
    }

    if (sourceTypesParam) {
        const sourceTypes = sourceTypesParam.split(',').filter(Boolean)
        if (sourceTypes.length === 0) throw error(400, 'source_types must not be empty')

        const configs = await Promise.all(sourceTypes.map(getOAuthManifestForSourceType))
        const config = configs[0]
        if (
            !config ||
            configs.some((candidate) => !candidate || candidate.provider !== config.provider)
        ) {
            throw error(501, `OAuth not implemented for source_type=${sourceTypes[0]}`)
        }
        const { info } = await loadConnectorSetupForSourceType(sourceTypes[0])
        if (!(await isProviderConfigured(config.provider, config))) {
            throw error(412, notConfiguredMessage(config, info?.name ?? config.provider))
        }

        const block = individualConnectBlock({
            requestedSourceTypes: sourceTypes,
            info,
            oauthConfigured: true,
            orgSources: await sourcesRepository.getOrgWide(),
            email: user.email,
        })
        if (block) throw error(block.kind === 'covered' ? 409 : 403, block.message)

        return () =>
            generateAuthUrl({
                flow: { type: 'connect_source', sourceTypes, returnTo },
                userId: user.id,
            })
    }

    throw error(400, 'Either source_id or source_types must be provided')
}

export async function startConnectorOAuth(
    params: URLSearchParams,
    user: OAuthStartUser,
): Promise<OAuthAuthorization> {
    const authorize = await checkConnectorOAuthStart(params, user)
    return authorize()
}
