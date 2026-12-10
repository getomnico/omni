import { FlaskConical } from '@lucide/svelte'
import type { OmniExtension } from '$lib/extensions/types'
import ContractChatSlot from './ContractChatSlot.svelte'

const extension: OmniExtension = {
    id: 'contract',
    adminNav: [
        {
            id: 'contract',
            href: '/admin/settings/contract',
            label: 'Contract Extension',
            icon: FlaskConical,
            order: 100,
        },
    ],
    slots: {
        'chat.afterMessages': ContractChatSlot,
    },
}

export default extension
