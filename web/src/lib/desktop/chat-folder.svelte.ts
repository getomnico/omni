import {
    fetchAppFolders,
    folderStatus,
    storeChatFolder,
    storedChatFolder,
    type AppFolder,
    type AppFolders,
    type ChatFolder,
    type ChatFolderStatus,
} from '$lib/desktop/folders'

/**
 * Which folder each chat works in, as this computer's app remembers it, and the folders the app
 * shares right now. Shared by the chat header and the chat page.
 */
class ChatFolders {
    /** Bumped on every change, so reads of the stored folders re-run. */
    #version = $state(0)
    /** Undefined until the first refresh finishes. */
    appFolders = $state<AppFolders | undefined>(undefined)

    folderOf(chatId: string): ChatFolder | null {
        void this.#version
        return storedChatFolder(chatId)
    }

    /** Until the app's folders are known, a stored folder counts as ready. */
    statusOf(folder: ChatFolder): ChatFolderStatus {
        return this.appFolders === undefined ? 'ready' : folderStatus(folder, this.appFolders)
    }

    /** The app's current settings for a folder, once it is known to be shared. */
    sharedFolder(folder: ChatFolder): AppFolder | null {
        return this.appFolders?.find((f) => f.rootId === folder.rootId) ?? null
    }

    setFolder(chatId: string, folder: ChatFolder | null): void {
        storeChatFolder(chatId, folder)
        this.#version++
    }

    async refresh(): Promise<void> {
        try {
            this.appFolders = await fetchAppFolders()
        } catch (error) {
            console.error('Failed to load the folders this app shares', error)
        }
    }
}

export const chatFolders = new ChatFolders()
