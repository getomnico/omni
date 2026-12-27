import { fail } from '@sveltejs/kit'
import { requireAdmin } from '$lib/server/authHelpers'
import {
    GLOBAL_CONFIGURATION_KEYS,
    getTypedGlobal,
    setTypedGlobal,
} from '$lib/server/db/configuration'
import { DEFAULT_WORKSPACE_MEMORY_MODE } from '$lib/types/configuration'
import type { PageServerLoad, Actions } from './$types'
import { emitSettingsChanged } from '$lib/server/extensions/admin-events'

export const load: PageServerLoad = async ({ locals }) => {
    requireAdmin(locals)
    const config = await getTypedGlobal(GLOBAL_CONFIGURATION_KEYS.MEMORY_MODE_DEFAULT)
    return { enabled: (config?.value ?? DEFAULT_WORKSPACE_MEMORY_MODE) === 'on' }
}

export const actions: Actions = {
    save: async (event) => {
        const { request, locals } = event
        requireAdmin(locals)

        const mode = (await request.formData()).get('mode')
        if (mode !== 'on' && mode !== 'off') {
            return fail(400, { error: 'Invalid setting' })
        }

        try {
            const before = await getTypedGlobal(GLOBAL_CONFIGURATION_KEYS.MEMORY_MODE_DEFAULT)
            await setTypedGlobal(GLOBAL_CONFIGURATION_KEYS.MEMORY_MODE_DEFAULT, { value: mode })
            await emitSettingsChanged(event, {
                area: 'workspace',
                setting: GLOBAL_CONFIGURATION_KEYS.MEMORY_MODE_DEFAULT,
                before: { value: before?.value ?? DEFAULT_WORKSPACE_MEMORY_MODE },
                after: { value: mode },
                safe: ['value'],
            })
            return { success: true }
        } catch (err) {
            console.error('Failed to update memory settings:', err)
            return fail(500, { error: "Couldn't save the setting" })
        }
    },
}
