import { serviceFetch } from '$lib/server/service-secret'
import { error, redirect } from '@sveltejs/kit'
import type { PageServerLoad, Actions } from './$types'
import { requireAdmin } from '$lib/server/authHelpers'
import { getSourceById, updateSourceById } from '$lib/server/db/sources'
import { getConfig } from '$lib/server/config'
import { AuthType, ServiceProvider, SourceType, type ImapSourceConfig } from '$lib/types'
import { serviceCredentialsRepository } from '$lib/server/repositories/service-credentials'
import { db } from '$lib/server/db'
import { serviceCredentials } from '$lib/server/db/schema'
import { eq } from 'drizzle-orm'
import { emitCredentialsSaved, emitSourceUpdated } from '$lib/server/extensions/admin-events'

export const load: PageServerLoad = async ({ params, locals }) => {
    requireAdmin(locals)

    const source = await getSourceById(params.sourceId)

    if (!source) {
        throw error(404, 'Source not found')
    }

    if (source.sourceType !== SourceType.IMAP) {
        throw error(400, 'Invalid source type for this page')
    }

    // Return the principal_email (username) so the form can pre-fill it.
    // The encrypted password is never returned to the client.
    const creds = await db.query.serviceCredentials.findFirst({
        where: eq(serviceCredentials.sourceId, params.sourceId),
    })

    return {
        source,
        principalEmail: creds?.principalEmail ?? null,
    }
}

export const actions: Actions = {
    default: async (event) => {
        const { request, params, locals, fetch } = event
        const user = locals.user
        if (!user || user.role !== 'admin') {
            throw error(403, 'Admin access required')
        }

        const source = await getSourceById(params.sourceId)
        if (!source) {
            throw error(404, 'Source not found')
        }

        if (source.sourceType !== SourceType.IMAP) {
            throw error(400, 'Invalid source type')
        }

        const formData = await request.formData()

        const isActive = formData.has('enabled')
        const host = (formData.get('host') as string | null)?.trim() ?? ''
        const portStr = formData.get('port') as string | null
        const username = (formData.get('username') as string | null)?.trim() ?? ''
        const password = (formData.get('password') as string | null) ?? ''
        const folderAllowlist = (formData.getAll('folderAllowlist') as string[]).filter(Boolean)
        const folderDenylist = (formData.getAll('folderDenylist') as string[]).filter(Boolean)
        const maxSizeMbStr = formData.get('maxMessageSizeMb') as string | null

        if (!host) {
            throw error(400, 'IMAP server host is required')
        }

        const port = parseInt(portStr ?? '993', 10)
        if (isNaN(port) || port < 1 || port > 65535) {
            throw error(400, 'Port must be between 1 and 65535')
        }

        const maxMessageSizeMb = parseInt(maxSizeMbStr ?? '0', 10) || 0

        try {
            const existingConfig = (source.config as Partial<ImapSourceConfig>) ?? {}

            const config: ImapSourceConfig = {
                display_name: existingConfig.display_name,
                host,
                port,
                encryption: 'tls',
                folder_allowlist: folderAllowlist,
                folder_denylist: folderDenylist,
                max_message_size: maxMessageSizeMb > 0 ? maxMessageSizeMb * 1024 * 1024 : 0,
                sync_enabled: isActive,
            }

            await updateSourceById(source.id, { isActive, config })
            await emitSourceUpdated(event, source)

            if (password && username) {
                const previous = await serviceCredentialsRepository.getOrgCredsBySourceId(source.id)
                const stored = await serviceCredentialsRepository.create({
                    sourceId: source.id,
                    provider: ServiceProvider.IMAP,
                    authType: AuthType.BASIC_AUTH,
                    principalEmail: username,
                    credentials: { username, password },
                    config: {},
                })
                await emitCredentialsSaved(event, {
                    sourceId: source.id,
                    provider: stored.provider,
                    ownerUserId: null,
                    before: previous,
                    principalEmail: stored.principalEmail,
                    config: stored.config,
                    secretReplaced: true,
                })
            }

            if (isActive) {
                const connectorManagerUrl = getConfig().services.connectorManagerUrl
                try {
                    await serviceFetch(`${connectorManagerUrl}/sync/${source.id}`, {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                    })
                } catch (err) {
                    console.error(`Failed to trigger sync for IMAP source ${source.id}:`, err)
                }
            }
        } catch (err) {
            console.error('Failed to save IMAP settings:', err)
            throw error(500, 'Failed to save configuration')
        }

        throw redirect(303, '/admin/settings/integrations')
    },
}
