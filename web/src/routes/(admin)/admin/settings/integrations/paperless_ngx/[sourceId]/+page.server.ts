import { serviceFetch } from '$lib/server/service-secret'
import { error, redirect } from '@sveltejs/kit'
import type { PageServerLoad, Actions } from './$types'
import { requireAdmin } from '$lib/server/authHelpers'
import { getSourceById, updateSourceById } from '$lib/server/db/sources'
import { getConfig } from '$lib/server/config'
import { AuthType, ServiceProvider, SourceType, type PaperlessNgxSourceConfig } from '$lib/types'
import { serviceCredentialsRepository } from '$lib/server/repositories/service-credentials'
import { emitCredentialsSaved, emitSourceUpdated } from '$lib/server/extensions/admin-events'

export const load: PageServerLoad = async ({ params, locals }) => {
    requireAdmin(locals)

    const source = await getSourceById(params.sourceId)

    if (!source) {
        throw error(404, 'Source not found')
    }

    if (source.sourceType !== SourceType.PAPERLESS_NGX) {
        throw error(400, 'Invalid source type for this page')
    }

    const storedKeys = await serviceCredentialsRepository.getStoredOrgCredentialKeys(source.id)

    return { source, storedCredentials: { apiKey: storedKeys.has('api_key') } }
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

        if (source.sourceType !== SourceType.PAPERLESS_NGX) {
            throw error(400, 'Invalid source type')
        }

        const formData = await request.formData()

        const isActive = formData.has('enabled')
        const baseUrl = (formData.get('base_url') as string | null)?.trim().replace(/\/$/, '') ?? ''
        const apiKey = (formData.get('api_key') as string | null) ?? ''

        if (!baseUrl) {
            throw error(400, 'Paperless-ngx URL is required')
        }

        try {
            const config: PaperlessNgxSourceConfig = {
                base_url: baseUrl,
                sync_enabled: isActive,
            }

            await updateSourceById(source.id, { isActive, config })
            await emitSourceUpdated(event, source)

            if (apiKey) {
                const previous = await serviceCredentialsRepository.getOrgCredsBySourceId(source.id)
                const stored = await serviceCredentialsRepository.create({
                    sourceId: source.id,
                    provider: ServiceProvider.PAPERLESS_NGX,
                    authType: AuthType.API_KEY,
                    principalEmail: null,
                    credentials: { api_key: apiKey },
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
                    console.error(
                        `Failed to trigger sync for Paperless-ngx source ${source.id}:`,
                        err,
                    )
                }
            }
        } catch (err) {
            console.error('Failed to save Paperless-ngx settings:', err)
            throw error(500, 'Failed to save configuration')
        }

        throw redirect(303, '/admin/settings/integrations')
    },
}
