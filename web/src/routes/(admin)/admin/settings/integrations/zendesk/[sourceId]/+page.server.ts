import { serviceFetch } from '$lib/server/service-secret'
import { error, redirect } from '@sveltejs/kit'
import type { PageServerLoad, Actions } from './$types'
import { requireAdmin } from '$lib/server/authHelpers'
import { getSourceById, updateSourceById } from '$lib/server/db/sources'
import { getConfig } from '$lib/server/config'
import { AuthType, ServiceProvider, SourceType, type ZendeskSourceConfig } from '$lib/types'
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

    if (source.sourceType !== SourceType.ZENDESK) {
        throw error(400, 'Invalid source type for this page')
    }

    const creds = await db.query.serviceCredentials.findFirst({
        where: eq(serviceCredentials.sourceId, params.sourceId),
    })

    return {
        source,
        principalEmail: creds?.principalEmail ?? null,
        authType: creds?.authType ?? null,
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

        if (source.sourceType !== SourceType.ZENDESK) {
            throw error(400, 'Invalid source type')
        }

        const formData = await request.formData()

        const isActive = formData.has('enabled')
        const syncTickets = formData.has('syncTickets')
        const syncHelpCenter = formData.has('syncHelpCenter')
        const email = (formData.get('email') as string | null)?.trim() ?? ''
        const apiToken = (formData.get('apiToken') as string | null) ?? ''
        const accessToken = (formData.get('accessToken') as string | null) ?? ''
        const credentialType = formData.get('credentialType')

        if (credentialType !== 'api_token' && credentialType !== 'access_token') {
            throw error(400, 'Unknown credential type')
        }
        const isAccessToken = credentialType === 'access_token'

        if (!syncTickets && !syncHelpCenter) {
            throw error(400, 'Select at least one thing to sync')
        }

        const creds = await db.query.serviceCredentials.findFirst({
            where: eq(serviceCredentials.sourceId, source.id),
        })
        if (!isAccessToken) {
            if (apiToken) {
                if (!email) {
                    throw error(400, 'Admin email is required when updating the API token')
                }
            } else if (email && email !== creds?.principalEmail) {
                throw error(400, 'Enter the API token to change the admin email')
            }
        }
        if (isActive && !creds && !apiToken && !accessToken) {
            throw error(
                400,
                'Enter admin email and API token, or an access token, before enabling this source',
            )
        }

        try {
            // Spread keeps unrelated keys; the subdomain is never taken from the form.
            const config: ZendeskSourceConfig = {
                ...(source.config as ZendeskSourceConfig),
                sync_tickets: syncTickets,
                sync_help_center: syncHelpCenter,
            }

            await updateSourceById(source.id, { isActive, config })
            await emitSourceUpdated(event, source)

            const newCredential = isAccessToken
                ? accessToken
                    ? {
                          authType: AuthType.BEARER_TOKEN,
                          principalEmail: null,
                          credentials: { access_token: accessToken },
                      }
                    : null
                : apiToken
                  ? {
                        authType: AuthType.API_KEY,
                        principalEmail: email,
                        credentials: { email, api_token: apiToken },
                    }
                  : null
            if (newCredential) {
                const previous = await serviceCredentialsRepository.getOrgCredsBySourceId(source.id)
                const stored = await serviceCredentialsRepository.create({
                    sourceId: source.id,
                    provider: ServiceProvider.ZENDESK,
                    ...newCredential,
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
                    console.error(`Failed to trigger sync for Zendesk source ${source.id}:`, err)
                }
            }
        } catch (err) {
            console.error('Failed to save Zendesk settings:', err)
            throw error(500, 'Failed to save configuration')
        }

        throw redirect(303, '/admin/settings/integrations')
    },
}
