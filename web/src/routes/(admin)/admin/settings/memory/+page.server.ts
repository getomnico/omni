import { fail } from '@sveltejs/kit'
import { requireAdmin } from '$lib/server/authHelpers'
import {
    GLOBAL_CONFIGURATION_KEYS,
    getTypedGlobal,
    setTypedGlobal,
} from '$lib/server/db/configuration'
import { DEFAULT_WORKSPACE_MEMORY_MODE } from '$lib/types/configuration'
import type { PageServerLoad, Actions } from './$types'

export const load: PageServerLoad = async ({ locals }) => {
    requireAdmin(locals)
    const config = await getTypedGlobal(GLOBAL_CONFIGURATION_KEYS.MEMORY_MODE_DEFAULT)
    return { enabled: (config?.value ?? DEFAULT_WORKSPACE_MEMORY_MODE) === 'on' }
}

export const actions: Actions = {
    save: async ({ request, locals }) => {
        requireAdmin(locals)

        const mode = (await request.formData()).get('mode')
        if (mode !== 'on' && mode !== 'off') {
            return fail(400, { error: 'Invalid setting' })
        }

        try {
            await setTypedGlobal(GLOBAL_CONFIGURATION_KEYS.MEMORY_MODE_DEFAULT, { value: mode })
            return { success: true }
        } catch (err) {
            console.error('Failed to update memory settings:', err)
            return fail(500, { error: "Couldn't save the setting" })
        }
    },
}
