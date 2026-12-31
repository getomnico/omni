import { fail, redirect } from '@sveltejs/kit'
import { GLOBAL_CONFIGURATION_KEYS, getTypedGlobal } from '$lib/server/db/configuration'
import { DEFAULT_WORKSPACE_MEMORY_MODE } from '$lib/types/configuration'
import { setUserMemoryMode } from '$lib/server/db/userConfiguration'
import { ProjectRepository } from '$lib/server/db/projects'
import { loadMemoryPage } from '$lib/server/memory'
import type { PageServerLoad, Actions } from './$types'

async function workspaceAllowsMemory(): Promise<boolean> {
    const config = await getTypedGlobal(GLOBAL_CONFIGURATION_KEYS.MEMORY_MODE_DEFAULT)
    return (config?.value ?? DEFAULT_WORKSPACE_MEMORY_MODE) === 'on'
}

export const load: PageServerLoad = async ({ locals, url }) => {
    if (!locals.user) {
        throw redirect(302, '/login')
    }

    const projectFilter = url.searchParams.get('project')
    const [allowed, projects, memory] = await Promise.all([
        workspaceAllowsMemory(),
        new ProjectRepository().getByUserId(locals.user.id),
        loadMemoryPage(locals.user.id, url, projectFilter),
    ])

    return {
        workspaceAllowsMemory: allowed,
        enabled: allowed && locals.user.memoryMode !== 'off',
        projects: projects.map(({ id, name }) => ({ id, name })),
        projectFilter,
        memory,
        timezone: locals.user.configuration.timezone,
    }
}

export const actions: Actions = {
    save: async ({ request, locals }) => {
        if (!locals.user) {
            throw redirect(302, '/login')
        }

        const mode = (await request.formData()).get('mode')
        if (mode !== 'on' && mode !== 'off') {
            return fail(400, { error: 'Invalid setting' })
        }
        if (!(await workspaceAllowsMemory())) {
            return fail(400, { error: 'Memory is off for your workspace.' })
        }

        try {
            await setUserMemoryMode(locals.user.id, mode)
            return { success: true }
        } catch (err) {
            console.error('Failed to update memory setting:', err)
            return fail(500, { error: "Couldn't save the setting" })
        }
    },
}
