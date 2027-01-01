// Numbers are always written the English way. Following the browser's locale would show
// lakh and crore (12,34,567 or 1.2Cr) to some readers instead of millions and billions.
export const NUMBER_LOCALE = 'en-US'

const full = new Intl.NumberFormat(NUMBER_LOCALE)
const compact = new Intl.NumberFormat(NUMBER_LOCALE, {
    notation: 'compact',
    maximumFractionDigits: 1,
})

export function formatNumber(value: number): string {
    return full.format(value)
}

export function formatCompactNumber(value: number): string {
    return compact.format(value)
}
