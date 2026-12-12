import { eq } from 'drizzle-orm'
import type { PostgresJsDatabase } from 'drizzle-orm/postgres-js'
import { db } from './index'
import { chatLocalFolders } from './schema'
import type { ChatLocalFolder } from './schema'
import * as schema from './schema'

export class ChatLocalFolderRepository {
    private db: PostgresJsDatabase<typeof schema>

    constructor(dbInstance: PostgresJsDatabase<typeof schema> = db) {
        this.db = dbInstance
    }

    async get(chatId: string): Promise<ChatLocalFolder | null> {
        const [row] = await this.db
            .select()
            .from(chatLocalFolders)
            .where(eq(chatLocalFolders.chatId, chatId))
        return row ?? null
    }

    /** Attaching a different folder clears any "allow edits" choice made for the old one. */
    async attach(
        chatId: string,
        deviceId: string,
        rootId: string,
        rootLabel: string,
    ): Promise<ChatLocalFolder> {
        const [row] = await this.db
            .insert(chatLocalFolders)
            .values({ chatId, deviceId, rootId, rootLabel })
            .onConflictDoUpdate({
                target: chatLocalFolders.chatId,
                set: {
                    deviceId,
                    rootId,
                    rootLabel,
                    editsApprovalId: null,
                    attachedAt: new Date(),
                },
            })
            .returning()
        return row
    }

    async detach(chatId: string): Promise<boolean> {
        const rows = await this.db
            .delete(chatLocalFolders)
            .where(eq(chatLocalFolders.chatId, chatId))
            .returning({ chatId: chatLocalFolders.chatId })
        return rows.length > 0
    }

    /** Records the approval where the user allowed edits for the rest of the chat. */
    async allowEdits(chatId: string, approvalId: string): Promise<boolean> {
        const rows = await this.db
            .update(chatLocalFolders)
            .set({ editsApprovalId: approvalId })
            .where(eq(chatLocalFolders.chatId, chatId))
            .returning({ chatId: chatLocalFolders.chatId })
        return rows.length > 0
    }
}

export const chatLocalFolderRepository = new ChatLocalFolderRepository()
