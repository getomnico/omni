import { serviceFetch } from '$lib/server/service-secret'
import { error, redirect } from '@sveltejs/kit'
import type { PageServerLoad, Actions } from './$types'
import { requireAdmin } from '$lib/server/authHelpers'
import { getSourceById, updateSourceById } from '$lib/server/db/sources'
import { getConfig } from '$lib/server/config'
import { SourceType } from '$lib/types'
import { emitSourceUpdated } from '$lib/server/extensions/admin-events'
import { serviceCredentialsRepository } from '$lib/server/repositories/service-credentials'
import { getOAuthAppStatus } from '$lib/server/oauth/appStatus'

export const load: PageServerLoad = async ({ params, locals }) => {
    const { user } = requireAdmin(locals)

    const source = await getSourceById(params.sourceId)

    if (!source) {
        throw error(404, 'Source not found')
    }

    if (source.sourceType !== SourceType.HUBSPOT) {
        throw error(400, 'Invalid source type for this page')
    }

    const actionCredentials = await serviceCredentialsRepository.getByUserAndSource(
        source.id,
        user.id,
    )

    return {
        source,
        oauthApp: await getOAuthAppStatus(source),
        isAdmin: user.role === 'admin',
        signedIn: actionCredentials !== null,
        authorizedAccount: actionCredentials?.principalEmail ?? null,
    }
}

export const actions: Actions = {
    default: async (event) => {
        const { request, params, locals } = event
        const user = locals.user
        if (!user || user.role !== 'admin') {
            throw error(403, 'Admin access required')
        }

        const source = await getSourceById(params.sourceId)
        if (!source) {
            throw error(404, 'Source not found')
        }

        if (source.sourceType !== SourceType.HUBSPOT) {
            throw error(400, 'Invalid source type')
        }

        const formData = await request.formData()
        const isActive = formData.has('enabled')

        try {
            await updateSourceById(source.id, {
                isActive,
                config: source.config || {},
            })
            await emitSourceUpdated(event, source)

            if (isActive) {
                const connectorManagerUrl = getConfig().services.connectorManagerUrl
                try {
                    await serviceFetch(`${connectorManagerUrl}/sync/${source.id}`, {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                    })
                } catch (err) {
                    console.error(`Failed to trigger sync for source ${source.id}:`, err)
                }
            }
        } catch (err) {
            console.error('Failed to save HubSpot settings:', err)
            throw error(500, 'Failed to save configuration')
        }

        throw redirect(303, '/admin/settings/integrations')
    },
}
