import { error } from '@sveltejs/kit'
import type { PageServerLoad } from './$types.js'
import { requireActiveUser } from '$lib/server/authHelpers.js'
import { SkillRepository } from '$lib/server/db/skills.js'

export const load: PageServerLoad = async ({ locals, params }) => {
    const { user } = requireActiveUser(locals)
    const skill = await new SkillRepository().getVisibleById(params.skillId, user.id)
    if (!skill || skill.ownerId !== user.id) {
        error(404, 'Skill not found')
    }
    return { user, skill }
}
