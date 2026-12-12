import { error, fail, redirect } from '@sveltejs/kit'
import type { PageServerLoad, Actions } from './$types'
import { requireAdmin } from '$lib/server/authHelpers'
import { getSourceById, updateSourceById } from '$lib/server/db/sources'
import { getConfig } from '$lib/server/config'
import { SourceType, type GitHubSourceConfig } from '$lib/types'

function parseList(value: FormDataEntryValue | null): string[] {
    if (typeof value !== 'string') return []
    return [...new Set(value.split(/[\s,]+/).filter(Boolean))]
}

export const load: PageServerLoad = async ({ params, locals }) => {
    requireAdmin(locals)

    const source = await getSourceById(params.sourceId)

    if (!source) {
        throw error(404, 'Source not found')
    }

    if (source.sourceType !== SourceType.GITHUB) {
        throw error(400, 'Invalid source type for this page')
    }

    const config = source.config as GitHubSourceConfig
    return {
        source,
        repos: config.repos ?? [],
        orgs: config.orgs ?? [],
        users: config.users ?? [],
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

        if (source.sourceType !== SourceType.GITHUB) {
            throw error(400, 'Invalid source type')
        }

        const formData = await request.formData()
        const isActive = formData.has('enabled')
        const repos = parseList(formData.get('repos'))
        const orgs = parseList(formData.get('orgs'))
        const users = parseList(formData.get('users'))

        const invalidRepo = repos.find((repo) => !/^[^/]+\/[^/]+$/.test(repo))
        if (invalidRepo) {
            return fail(400, { error: `"${invalidRepo}" is not in owner/name form` })
        }

        try {
            await updateSourceById(source.id, {
                isActive,
                config: { ...(source.config as GitHubSourceConfig), repos, orgs, users },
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
            console.error('Failed to save GitHub settings:', err)
            throw error(500, 'Failed to save configuration')
        }

        throw redirect(303, '/admin/settings/integrations')
    },
}
