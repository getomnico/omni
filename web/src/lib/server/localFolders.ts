import { chatLocalFolderRepository } from '$lib/server/db/chatLocalFolders'
import { deviceRepository, type DesktopPlatform } from '$lib/server/db/devices'
import { getDeviceRoots, type DeviceRoot } from '$lib/server/desktopChannel'

export interface DeviceFolders {
    deviceId: string
    deviceName: string
    platform: DesktopPlatform
    /** Null when the desktop app on this device isn't connected. */
    roots: DeviceRoot[] | null
}

export interface ChatFolder {
    deviceId: string
    rootId: string
    label: string
    editsAllowed: boolean
}

export type AttachOutcome =
    | { ok: true; folder: ChatFolder }
    | { ok: false; status: 404 | 409; error: string }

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

export async function getChatFolder(chatId: string): Promise<ChatFolder | null> {
    const row = await chatLocalFolderRepository.get(chatId)
    if (!row) return null
    return {
        deviceId: row.deviceId,
        rootId: row.rootId,
        label: row.rootLabel,
        editsAllowed: row.editsApprovalId !== null,
    }
}

/** The folder must be shared right now by one of the user's own devices. */
export async function attachChatFolder(
    userId: string,
    chatId: string,
    deviceId: string,
    rootId: string,
): Promise<AttachOutcome> {
    const devices = await deviceRepository.listActiveForUser(userId)
    if (!devices.some((device) => device.id === deviceId)) {
        return { ok: false, status: 404, error: 'Device not found' }
    }
    const roots = await getDeviceRoots(deviceId)
    if (roots === null) {
        return { ok: false, status: 409, error: 'The desktop app on this device is not connected' }
    }
    const root = roots.find((candidate) => candidate.rootId === rootId)
    if (!root) {
        return { ok: false, status: 404, error: 'The device does not share this folder' }
    }
    const row = await chatLocalFolderRepository.attach(chatId, deviceId, root.rootId, root.label)
    return {
        ok: true,
        folder: {
            deviceId: row.deviceId,
            rootId: row.rootId,
            label: row.rootLabel,
            editsAllowed: false,
        },
    }
}
