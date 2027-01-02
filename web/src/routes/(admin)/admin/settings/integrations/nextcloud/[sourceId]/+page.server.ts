import { serviceFetch } from '$lib/server/service-secret'
import { error, redirect } from '@sveltejs/kit'
import type { PageServerLoad, Actions } from './$types'
import { requireAdmin } from '$lib/server/authHelpers'
import { getSourceById, updateSourceById } from '$lib/server/db/sources'
import { getConfig } from '$lib/server/config'
import { AuthType, ServiceProvider, SourceType, type NextcloudSourceConfig } from '$lib/types'
import { serviceCredentialsRepository } from '$lib/server/repositories/service-credentials'
import { db } from '$lib/server/db'
import { serviceCredentials } from '$lib/server/db/schema'
import { eq } from 'drizzle-orm'
import { hasUserLogin } from '$lib/user-login'
import { emitCredentialsSaved, emitSourceUpdated } from '$lib/server/extensions/admin-events'

export const load: PageServerLoad = async ({ params, locals }) => {
    requireAdmin(locals)

    const source = await getSourceById(params.sourceId)

    if (!source || hasUserLogin(source)) {
        throw error(404, 'Source not found')
    }

    if (source.sourceType !== SourceType.NEXTCLOUD) {
        throw error(400, 'Invalid source type for this page')
    }

    const creds = await db.query.serviceCredentials.findFirst({
        where: eq(serviceCredentials.sourceId, params.sourceId),
    })

    const storedKeys = await serviceCredentialsRepository.getStoredOrgCredentialKeys(source.id)

    return {
        source,
        principalEmail: creds?.principalEmail ?? null,
        storedCredentials: { password: storedKeys.has('password') },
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
        if (!source || hasUserLogin(source)) {
            throw error(404, 'Source not found')
        }

        if (source.sourceType !== SourceType.NEXTCLOUD) {
            throw error(400, 'Invalid source type')
        }

        const formData = await request.formData()

        const isActive = formData.has('enabled')
        const serverUrl = (formData.get('serverUrl') as string | null)?.trim() ?? ''
        const username = (formData.get('username') as string | null)?.trim() ?? ''
        const password = (formData.get('password') as string | null) ?? ''
        const basePath = (formData.get('basePath') as string | null)?.trim() || '/'
        const extensionAllowlistRaw = (formData.get('extensionAllowlist') as string | null) ?? ''
        const extensionDenylistRaw = (formData.get('extensionDenylist') as string | null) ?? ''
        const maxFileSizeMbStr = formData.get('maxFileSizeMb') as string | null

        if (!serverUrl) {
            throw error(400, 'Nextcloud server URL is required')
        }

        const maxFileSizeMb = parseInt(maxFileSizeMbStr ?? '0', 10) || 0

        const parseCommaSeparated = (value: string): string[] =>
            value
                .split(',')
                .map((s) => s.trim())
                .filter((s) => s.length > 0)

        try {
            const config: NextcloudSourceConfig = {
                server_url: serverUrl.replace(/\/+$/, ''),
                base_path: basePath,
                extension_allowlist: parseCommaSeparated(extensionAllowlistRaw),
                extension_denylist: parseCommaSeparated(extensionDenylistRaw),
                max_file_size: maxFileSizeMb > 0 ? maxFileSizeMb * 1024 * 1024 : 0,
                sync_enabled: isActive,
            }

            await updateSourceById(source.id, { isActive, config })
            await emitSourceUpdated(event, source)

            if (password && username) {
                const previous = await serviceCredentialsRepository.getOrgCredsBySourceId(source.id)
                const stored = await serviceCredentialsRepository.create({
                    sourceId: source.id,
                    provider: ServiceProvider.NEXTCLOUD,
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
                    console.error(`Failed to trigger sync for Nextcloud source ${source.id}:`, err)
                }
            }
        } catch (err) {
            console.error('Failed to save Nextcloud settings:', err)
            throw error(500, 'Failed to save configuration')
        }

        throw redirect(303, '/admin/settings/integrations')
    },
}
