import { env } from '$env/dynamic/private'
import type { LayoutServerLoad } from './$types.js'

export const load: LayoutServerLoad = async () => {
    return {
        doclingEnabled: env.DOCLING_ENABLED === 'true',
    }
}
