// web/src/lib/themes/dark.ts
import type { Theme } from './types'
import omniLogoLight from '$lib/images/icons/omni-logo-256.png'
import omniLogoDark from '$lib/images/icons/omni-logo-dark-256.png'

export const dark: Theme = {
    id: 'dark',
    name: 'Dark',
    colorScheme: 'dark',
    omniLogoLight,
    omniLogoDark,
    omniName: 'omni',
}
