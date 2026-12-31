import type { Logger } from '$lib/server/logger'
import type { ChatPageLoadContext, OmniServerExtension } from './types'
import { withTimeout } from './timeout'

export const CHAT_PAGE_LOAD_TIMEOUT_MS = 2000

/**
 * Runs each extension's `chatPageLoad` in parallel. A slow or failing
 * extension must not break the chat page, so its error is logged and it gets
 * undefined.
 */
export async function loadChatPageExtensionData(
    extensions: OmniServerExtension[],
    ctx: ChatPageLoadContext,
    logger: Logger,
    timeoutMs: number = CHAT_PAGE_LOAD_TIMEOUT_MS,
): Promise<Record<string, unknown>> {
    const result: Record<string, unknown> = {}
    await Promise.all(
        extensions.map(async (ext) => {
            if (!ext.chatPageLoad) return
            try {
                result[ext.id] = await withTimeout(ext.chatPageLoad(ctx), timeoutMs, 'chatPageLoad')
            } catch (err) {
                logger.warn('Extension chatPageLoad failed', {
                    extensionId: ext.id,
                    chatId: ctx.chatId,
                    error: err instanceof Error ? err : String(err),
                })
                result[ext.id] = undefined
            }
        }),
    )
    return result
}
