import { SIDEBAR_WIDTH_COOKIE_NAME } from '$lib/components/ui/sidebar/constants.js'
import { parseSidebarWidth } from '$lib/components/ui/sidebar/width.js'
import type { LayoutServerLoad } from './$types.js'

export const load: LayoutServerLoad = ({ cookies }) => ({
    sidebarWidth: parseSidebarWidth(cookies.get(SIDEBAR_WIDTH_COOKIE_NAME)),
})
