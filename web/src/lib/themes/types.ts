export interface Theme {
    id: string
    name: string
    /**
     * Whether this theme is intended as a light or dark color scheme.
     * The runtime uses this to apply the appropriate Tailwind dark-mode class.
     */
    colorScheme: 'light' | 'dark'
    /** Logo URL to display when the UI is in light mode. */
    omniLogoLight: string
    /** Logo URL to display when the UI is in dark mode. */
    omniLogoDark: string
    /** Display name of the product shown next to the logo. */
    omniName: string
}
