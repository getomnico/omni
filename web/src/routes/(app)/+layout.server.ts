import { redirect } from '@sveltejs/kit'
import type { LayoutServerLoad } from './$types.js'
import { chatRepository } from '$lib/server/db/chats.js'
import { scheduledTasksEnabled } from '$lib/server/db/configuration.js'
import { setupRedirect } from '$lib/server/setup'
import { getUpdateNotice } from '$lib/server/update-notice'

export const load: LayoutServerLoad = async ({ locals, depends }) => {
    if (!locals.user) {
        throw redirect(302, '/login')
    }

    if (!locals.user.isActive) {
        throw redirect(302, '/login?error=account-inactive')
    }

    const setupTarget = await setupRedirect({ user: locals.user, logger: locals.logger })
    if (setupTarget) throw redirect(302, setupTarget)

    depends('app:recent_chats')
    const recentChatsLimit = 20
    const [starredChats, recentChatRows, scheduledEnabled] = await Promise.all([
        chatRepository.getByUserId(locals.user.id, { isStarred: true }),
        chatRepository.getByUserId(locals.user.id, {
            limit: recentChatsLimit + 1,
            isStarred: false,
        }),
        scheduledTasksEnabled(),
    ])
    const recentChatsHasMore = recentChatRows.length > recentChatsLimit
    const recentChats = recentChatsHasMore
        ? recentChatRows.slice(0, recentChatsLimit)
        : recentChatRows

    // Not awaited, so a slow or unreachable GitHub never holds up the page.
    const updateNotice = getUpdateNotice(locals.user, locals.logger).catch((error: Error) => {
        locals.logger.warn('Could not load the update notice', { error: error.message })
        return null
    })

    return {
        updateNotice,
        user: locals.user,
        starredChats,
        recentChats,
        recentChatsHasMore,
        scheduledTasksEnabled: scheduledEnabled,
    }
}
