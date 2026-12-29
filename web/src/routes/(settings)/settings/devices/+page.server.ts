import { fail, redirect } from '@sveltejs/kit'
import { listDesktopDevices, revokeDesktopDevice } from '$lib/server/desktop'
import { isDeviceConnected } from '$lib/server/desktopChannel'
import type { Actions, PageServerLoad } from './$types'

export const load: PageServerLoad = async ({ locals }) => {
    if (!locals.user) {
        throw redirect(302, '/login')
    }
    const devices = await listDesktopDevices(locals.user.id)
    const online = await Promise.all(devices.map((device) => isDeviceConnected(device.id)))
    return {
        devices: devices.map((device, i) => ({ ...device, online: online[i] })),
        currentDeviceId: locals.session?.deviceId ?? null,
    }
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
