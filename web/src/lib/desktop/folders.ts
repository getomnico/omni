import { z } from 'zod'

const deviceFoldersSchema = z.object({
    devices: z.array(
        z.object({
            deviceId: z.string(),
            deviceName: z.string(),
            roots: z.array(z.object({ rootId: z.string(), label: z.string() })).nullable(),
        }),
    ),
})

const chatFolderSchema = z.object({
    folder: z
        .object({
            deviceId: z.string(),
            rootId: z.string(),
            label: z.string(),
            editsAllowed: z.boolean(),
        })
        .nullable(),
})

export type DeviceFolders = z.infer<typeof deviceFoldersSchema>['devices']
export type ChatFolder = NonNullable<z.infer<typeof chatFolderSchema>['folder']>

/** A folder this computer shares, with the device the workspace knows it by. */
export interface AttachableFolder {
    deviceId: string
    rootId: string
    label: string
}

/**
 * - ready: the folder is shared by this computer, so local tools work.
 * - offline: the device that holds the folder isn't connected.
 * - removed: the device is connected but no longer shares the folder.
 * - other-device: the folder belongs to another computer of the same user.
 * - browser: this isn't the desktop app, so local tools can't run.
 */
export type ChatFolderStatus = 'ready' | 'offline' | 'removed' | 'other-device' | 'browser'

export function folderBridge() {
    return typeof window === 'undefined' ? undefined : window.omniDesktop?.files
}

async function request(input: string, init?: RequestInit): Promise<Response> {
    const response = await fetch(input, init)
    if (!response.ok) {
        const body: unknown = await response.json().catch(() => null)
        const message =
            typeof body === 'object' && body !== null && 'error' in body
                ? String((body as { error: unknown }).error)
                : `Request failed (${response.status})`
        throw new Error(message)
    }
    return response
}

export async function fetchDeviceFolders(): Promise<DeviceFolders> {
    const response = await request('/api/local-folders')
    return deviceFoldersSchema.parse(await response.json()).devices
}

export async function fetchChatFolder(chatId: string): Promise<ChatFolder | null> {
    const response = await request(`/api/chat/${chatId}/local-folder`)
    return chatFolderSchema.parse(await response.json()).folder
}

export async function attachChatFolder(chatId: string, folder: AttachableFolder): Promise<void> {
    await request(`/api/chat/${chatId}/local-folder`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ deviceId: folder.deviceId, rootId: folder.rootId }),
    })
}

export async function detachChatFolder(chatId: string): Promise<void> {
    await request(`/api/chat/${chatId}/local-folder`, { method: 'DELETE' })
}

/** The folders this computer shares that the workspace has heard about. */
export async function listAttachableFolders(): Promise<AttachableFolder[]> {
    const bridge = folderBridge()
    if (!bridge) return []
    const [local, devices] = await Promise.all([bridge.listFolders(), fetchDeviceFolders()])
    return local.flatMap((root) => {
        const device = devices.find((d) => d.roots?.some((r) => r.rootId === root.root_id))
        return device
            ? [{ deviceId: device.deviceId, rootId: root.root_id, label: root.label }]
            : []
    })
}

/** Opens the app's folder picker, then waits until the workspace can see the new folder. */
export async function pickAndShareFolder(): Promise<AttachableFolder | null> {
    const bridge = folderBridge()
    if (!bridge) return null
    const picked = await bridge.pickFolder()
    if (!picked) return null
    for (let attempt = 0; attempt < 10; attempt++) {
        const folders = await listAttachableFolders()
        const found = folders.find((f) => f.rootId === picked.root_id)
        if (found) return found
        await new Promise((resolve) => setTimeout(resolve, 500))
    }
    throw new Error('The folder was added, but the workspace has not seen it yet. Try again.')
}

export async function chatFolderStatus(folder: ChatFolder): Promise<ChatFolderStatus> {
    const bridge = folderBridge()
    if (!bridge) return 'browser'
    const device = (await fetchDeviceFolders()).find((d) => d.deviceId === folder.deviceId)
    if (!device || device.roots === null) return 'offline'
    if (!device.roots.some((r) => r.rootId === folder.rootId)) return 'removed'
    const local = await bridge.listFolders()
    return local.some((r) => r.root_id === folder.rootId) ? 'ready' : 'other-device'
}

const PROJECT_FOLDER_KEY = 'omni.desktop.projectFolder.'

/** Remembered in the app on this computer, not in the workspace. */
export function projectDefaultRootId(projectId: string): string | null {
    return localStorage.getItem(PROJECT_FOLDER_KEY + projectId)
}

export function setProjectDefaultRootId(projectId: string, rootId: string | null): void {
    if (rootId === null) localStorage.removeItem(PROJECT_FOLDER_KEY + projectId)
    else localStorage.setItem(PROJECT_FOLDER_KEY + projectId, rootId)
}
