import { z } from 'zod'

const deviceFoldersSchema = z.object({
    devices: z.array(
        z.object({
            deviceId: z.string(),
            deviceName: z.string(),
            roots: z
                .array(
                    z.object({
                        rootId: z.string(),
                        label: z.string(),
                        readOnly: z.boolean(),
                        allowCommands: z.boolean(),
                    }),
                )
                .nullable(),
        }),
    ),
})

const chatFolderSchema = z.object({
    deviceId: z.string(),
    rootId: z.string(),
    label: z.string(),
})

/** A folder this computer shares, with the device the workspace knows it by. */
export type ChatFolder = z.infer<typeof chatFolderSchema>

/** A folder the app shares right now, with what it lets the assistant do there. */
export type AppFolder = ChatFolder & { readOnly: boolean; allowCommands: boolean }

/** The folders the desktop app shares right now, or null when it isn't connected. */
export type AppFolders = AppFolder[] | null

/**
 * - ready: the app shares the folder, so local tools work.
 * - offline: the app isn't connected to the workspace.
 * - removed: the app no longer shares the folder.
 */
export type ChatFolderStatus = 'ready' | 'offline' | 'removed'

/** Present only in the desktop app, signed in with a device that can share folders. */
export function folderBridge() {
    return typeof window === 'undefined' ? undefined : window.omniDesktop?.files
}

function appDeviceId(): string | null {
    return typeof window === 'undefined' ? null : (window.omniDesktop?.deviceId ?? null)
}

/** The folders this computer's app shares, as the workspace last heard them. */
export async function fetchAppFolders(): Promise<AppFolders> {
    const deviceId = appDeviceId()
    if (deviceId === null) return null
    const response = await fetch('/api/local-folders')
    if (!response.ok) throw new Error(`Could not load your folders (${response.status})`)
    const { devices } = deviceFoldersSchema.parse(await response.json())
    const device = devices.find((d) => d.deviceId === deviceId)
    if (!device || device.roots === null) return null
    return device.roots.map((root) => ({ deviceId, ...root }))
}

/** Opens the app's folder picker, then waits until the workspace can see the new folder. */
export async function pickAndShareFolder(): Promise<AppFolder | null> {
    const bridge = folderBridge()
    if (!bridge) return null
    const picked = await bridge.pickFolder()
    if (!picked) return null
    for (let attempt = 0; attempt < 10; attempt++) {
        const found = (await fetchAppFolders())?.find((f) => f.rootId === picked.root_id)
        if (found) return found
        await new Promise((resolve) => setTimeout(resolve, 500))
    }
    throw new Error('The folder was added, but the workspace has not seen it yet. Try again.')
}

export function folderStatus(folder: ChatFolder, appFolders: AppFolders): ChatFolderStatus {
    if (appFolders === null) return 'offline'
    return appFolders.some((f) => f.rootId === folder.rootId) ? 'ready' : 'removed'
}

// Kept in the app's own storage on this computer. The workspace never stores which folder a chat
// uses; the app sends it with each run.
const CHAT_FOLDER_KEY = 'omni.desktop.chatFolder.'
const PROJECT_FOLDER_KEY = 'omni.desktop.projectFolder.'

/** The folder this computer's app uses for a chat, or null. */
export function storedChatFolder(chatId: string): ChatFolder | null {
    const deviceId = appDeviceId()
    if (deviceId === null) return null
    const raw = localStorage.getItem(CHAT_FOLDER_KEY + chatId)
    if (raw === null) return null
    let value: unknown
    try {
        value = JSON.parse(raw)
    } catch {
        localStorage.removeItem(CHAT_FOLDER_KEY + chatId)
        return null
    }
    const parsed = chatFolderSchema.safeParse(value)
    if (!parsed.success) {
        localStorage.removeItem(CHAT_FOLDER_KEY + chatId)
        return null
    }
    // Saved before the app signed in again, as a new device. The app keeps each account's folders
    // apart, so the folder is still this account's if the app shares it; if not, it shows as removed.
    return { ...parsed.data, deviceId }
}

export function storeChatFolder(chatId: string, folder: ChatFolder | null): void {
    if (folder === null) localStorage.removeItem(CHAT_FOLDER_KEY + chatId)
    else localStorage.setItem(CHAT_FOLDER_KEY + chatId, JSON.stringify(folder))
}

export function projectDefaultRootId(projectId: string): string | null {
    return localStorage.getItem(PROJECT_FOLDER_KEY + projectId)
}

export function setProjectDefaultRootId(projectId: string, rootId: string | null): void {
    if (rootId === null) localStorage.removeItem(PROJECT_FOLDER_KEY + projectId)
    else localStorage.setItem(PROJECT_FOLDER_KEY + projectId, rootId)
}

/** The query that tells the workspace which folder a new run works in. */
export function folderStreamParams(folder: ChatFolder): Record<string, string> {
    return { deviceId: folder.deviceId, rootId: folder.rootId }
}
