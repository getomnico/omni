import { deviceRepository, type DesktopPlatform } from '$lib/server/db/devices'
import { getDeviceRoots, type DeviceRoot } from '$lib/server/desktopChannel'

export interface DeviceFolders {
    deviceId: string
    deviceName: string
    platform: DesktopPlatform
    /** Null when the desktop app on this device isn't connected. */
    roots: DeviceRoot[] | null
}

export async function listLocalFolders(userId: string): Promise<DeviceFolders[]> {
    const devices = await deviceRepository.listActiveForUser(userId)
    return Promise.all(
        devices.map(async (device) => ({
            deviceId: device.id,
            deviceName: device.name,
            platform: device.platform,
            roots: await getDeviceRoots(device.id),
        })),
    )
}
