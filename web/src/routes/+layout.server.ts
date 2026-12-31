import { SIDEBAR_WIDTH_COOKIE_NAME } from '$lib/components/ui/sidebar/constants.js'
import { parseSidebarWidth } from '$lib/components/ui/sidebar/width.js'
import { loadLayoutExtensionData } from '$lib/server/extensions/layout.js'
import { serverExtensions } from '$lib/server/extensions/registry.js'
import type { LayoutServerLoad } from './$types.js'

export const load: LayoutServerLoad = async ({ cookies, locals }) => ({
    signedIn: locals.user?.isActive === true,
    sidebarWidth: parseSidebarWidth(cookies.get(SIDEBAR_WIDTH_COOKIE_NAME)),
    extensionData: locals.user
        ? await loadLayoutExtensionData(
              serverExtensions,
              { userId: locals.user.id, role: locals.user.role },
              locals.logger,
          )
        : {},
})
