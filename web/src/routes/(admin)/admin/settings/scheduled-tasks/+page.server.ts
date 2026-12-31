import { fail } from '@sveltejs/kit'
import { requireAdmin } from '$lib/server/authHelpers'
import {
    GLOBAL_CONFIGURATION_KEYS,
    scheduledTasksEnabled,
    setTypedGlobal,
} from '$lib/server/db/configuration'
import { emitSettingsChanged } from '$lib/server/extensions/admin-events'
import type { Actions, PageServerLoad } from './$types'

export const load: PageServerLoad = async ({ locals }) => {
    requireAdmin(locals)
    return { enabled: await scheduledTasksEnabled() }
}

export const actions: Actions = {
    save: async (event) => {
        requireAdmin(event.locals)
        const value = (await event.request.formData()).get('enabled')
        if (value !== 'true' && value !== 'false') return fail(400, { error: 'Invalid setting' })
        const enabled = value === 'true'

        try {
            const before = await scheduledTasksEnabled()
            await setTypedGlobal(GLOBAL_CONFIGURATION_KEYS.SCHEDULED_TASKS_ENABLED, { enabled })
            await emitSettingsChanged(event, {
                area: 'workspace',
                setting: GLOBAL_CONFIGURATION_KEYS.SCHEDULED_TASKS_ENABLED,
                before: { enabled: before },
                after: { enabled },
                safe: ['enabled'],
            })
            return { success: true }
        } catch (err) {
            console.error('Failed to update the scheduled tasks setting:', err)
            return fail(500, { error: "Couldn't save the setting" })
        }
    },
}
