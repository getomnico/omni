import { toast } from 'svelte-sonner'
import {
    attachChatFolder,
    chatFolderStatus,
    detachChatFolder,
    fetchChatFolder,
    type AttachableFolder,
    type ChatFolder,
    type ChatFolderStatus,
} from '$lib/desktop/folders'

/** The folder attached to one chat, and whether this app can use it right now. */
export class ChatFolderState {
    folder = $state<ChatFolder | null>(null)
    status = $state<ChatFolderStatus>('ready')

    async load(chatId: string): Promise<void> {
        try {
            this.folder = await fetchChatFolder(chatId)
            this.status = this.folder ? await chatFolderStatus(this.folder) : 'ready'
        } catch (error) {
            console.error('Failed to load the chat folder', error)
        }
    }

    async attach(chatId: string, folder: AttachableFolder): Promise<void> {
        try {
            await attachChatFolder(chatId, folder)
            await this.load(chatId)
        } catch (error) {
            toast.error(error instanceof Error ? error.message : 'Could not attach the folder')
        }
    }

    async detach(chatId: string): Promise<void> {
        try {
            await detachChatFolder(chatId)
            this.folder = null
        } catch (error) {
            toast.error(error instanceof Error ? error.message : 'Could not detach the folder')
        }
    }
}
