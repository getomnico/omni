import { fail, redirect } from '@sveltejs/kit'
import { listDesktopDevices, revokeDesktopDevice } from '$lib/server/desktop'
import type { Actions, PageServerLoad } from './$types'

export const load: PageServerLoad = async ({ locals }) => {
    if (!locals.user) {
        throw redirect(302, '/login')
    }
    return { devices: await listDesktopDevices(locals.user.id) }
}

export const actions: Actions = {
    revoke: async ({ request, locals }) => {
        if (!locals.user) {
            throw redirect(302, '/login')
        }
        const deviceId = (await request.formData()).get('deviceId')
        if (typeof deviceId !== 'string' || !deviceId) {
            return fail(400, { error: 'Missing device id' })
        }
        if (!(await revokeDesktopDevice(deviceId, locals.user.id))) {
            return fail(404, { error: 'Device not found' })
        }
        return { revoked: true }
    },
}
