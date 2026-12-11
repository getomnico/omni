import { error, redirect } from '@sveltejs/kit'
import { getMaxSyncedUsers } from '$lib/server/limits'
import type { PageServerLoad, Actions } from './$types'
import { requireAdmin } from '$lib/server/authHelpers'
import { getSourceById, updateSourceById, type UserFilterMode } from '$lib/server/db/sources'
import { getConfig } from '$lib/server/config'
import { SourceType } from '$lib/types'

const MICROSOFT_SOURCE_TYPES = new Set([
    SourceType.ONE_DRIVE,
    SourceType.OUTLOOK,
    SourceType.OUTLOOK_CALENDAR,
    SourceType.SHARE_POINT,
    SourceType.MS_TEAMS,
])

export const load: PageServerLoad = async ({ params, locals }) => {
    requireAdmin(locals)

    const source = await getSourceById(params.sourceId)

    if (!source) {
        throw error(404, 'Source not found')
    }

    if (!MICROSOFT_SOURCE_TYPES.has(source.sourceType as SourceType)) {
        throw error(400, 'Invalid source type for this page')
    }

    return {
        maxSyncedUsers: getMaxSyncedUsers(),
        source,
    }
}

export const actions: Actions = {
    default: async ({ request, params, locals }) => {
        const user = locals.user
        if (!user || user.role !== 'admin') {
            throw error(403, 'Admin access required')
        }

        const source = await getSourceById(params.sourceId)
        if (!source) {
            throw error(404, 'Source not found')
        }

        if (!MICROSOFT_SOURCE_TYPES.has(source.sourceType as SourceType)) {
            throw error(400, 'Invalid source type')
        }

        const formData = await request.formData()

        const isActive = formData.has('enabled')
        const userFilterMode = (formData.get('userFilterMode') as UserFilterMode) || 'all'
        const userWhitelist =
            userFilterMode === 'whitelist' ? (formData.getAll('userWhitelist') as string[]) : null
        const userBlacklist =
            userFilterMode === 'blacklist' ? (formData.getAll('userBlacklist') as string[]) : null

        const maxSyncedUsers = getMaxSyncedUsers()
        if (maxSyncedUsers && isActive) {
            if (userFilterMode !== 'whitelist' || !userWhitelist || userWhitelist.length === 0) {
                throw error(400, `Pick the users whose data is synced (up to ${maxSyncedUsers})`)
            }
            if (userWhitelist.length > maxSyncedUsers) {
                throw error(400, `Your plan syncs up to ${maxSyncedUsers} users`)
            }
        }

        if (
            isActive &&
            userFilterMode === 'whitelist' &&
            (!userWhitelist || userWhitelist.length === 0)
        ) {
            throw error(400, 'Whitelist mode requires at least one user')
        }

        try {
            await updateSourceById(source.id, {
                isActive,
                userFilterMode,
                userWhitelist,
                userBlacklist,
            })

            if (isActive) {
                const connectorManagerUrl = getConfig().services.connectorManagerUrl
                try {
                    await fetch(`${connectorManagerUrl}/sync/${source.id}`, {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                    })
                } catch (err) {
                    console.error(`Failed to trigger sync for source ${source.id}:`, err)
                }
            }
        } catch (err) {
            console.error('Failed to save Microsoft 365 settings:', err)
            throw error(500, 'Failed to save configuration')
        }

        throw redirect(303, '/admin/settings/integrations')
    },
}
