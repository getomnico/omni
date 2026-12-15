import { redirect } from '@sveltejs/kit'
import type { PageServerLoad } from './$types'

// The MCP servers list lives on the Sources page's MCP tab; this keeps old links working.
export const load: PageServerLoad = () => {
    throw redirect(308, '/admin/settings/integrations?tab=mcp')
}
