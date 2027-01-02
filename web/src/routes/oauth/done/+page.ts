import { READ_ONLY_NOTICE } from '$lib/utils/oauth-return'
import type { PageLoad } from './$types'

export const load: PageLoad = ({ url }) => {
    return {
        ok: url.searchParams.get('ok') === 'true',
        sourceId: url.searchParams.get('sourceId'),
        approvalId: url.searchParams.get('approvalId'),
        message: url.searchParams.get('message'),
        readOnly: url.searchParams.get('notice') === READ_ONLY_NOTICE,
    }
}
