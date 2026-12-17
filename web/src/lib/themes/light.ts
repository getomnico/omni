// web/src/lib/themes/light.ts
import type { Theme } from './types'
import omniLogoLight from '$lib/images/icons/omni-logo-256.png'
import omniLogoDark from '$lib/images/icons/omni-logo-dark-256.png'

export const light: Theme = {
    id: 'light',
    name: 'Light',
    colorScheme: 'light',
    omniLogoLight,
    omniLogoDark,
    omniName: 'omni',
}
