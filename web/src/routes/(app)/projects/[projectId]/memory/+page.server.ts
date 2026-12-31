import { error } from '@sveltejs/kit'
import { requireActiveUser } from '$lib/server/authHelpers.js'
import { ProjectRepository } from '$lib/server/db/projects.js'
import { loadMemoryPage } from '$lib/server/memory'
import type { PageServerLoad } from './$types.js'

export const load: PageServerLoad = async ({ locals, params, url }) => {
    const { user } = requireActiveUser(locals)

    const project = await new ProjectRepository().get(params.projectId)
    if (!project || project.userId !== user.id) {
        error(404, 'Project not found')
    }

    return {
        project: { id: project.id, name: project.name },
        memory: await loadMemoryPage(user.id, url, project.id),
        timezone: user.configuration.timezone,
    }
}
