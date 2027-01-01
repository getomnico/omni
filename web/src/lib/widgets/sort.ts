import type { TableCell } from './schema'

type Amount = { value: number; unit: string }

const SCALES: Record<string, number> = {
    k: 1e3,
    l: 1e5,
    lakh: 1e5,
    m: 1e6,
    mn: 1e6,
    mm: 1e6,
    cr: 1e7,
    b: 1e9,
    bn: 1e9,
    t: 1e12,
    tn: 1e12,
}

const UNIT = String.raw`[A-Z]{0,3}\p{Sc}|[A-Z]{3}|Rs\.?|kr\.?|zł|Kč|%`
const SCALE = Object.keys(SCALES).join('|')
const WITH_DOT_DECIMALS = amountPattern(',', '.')
const WITH_COMMA_DECIMALS = amountPattern('.', ',')
const BLANK = /^(?:[-–—]|n\/?a)?$/i

function amountPattern(group: string, decimal: string): RegExp {
    const separator = String.raw`[${group}\s'’]`
    // Groups of two before the last one cover Indian amounts such as 12,37,000.
    const digits = String.raw`(?:\d{1,3}(?:${separator}\d{2,3})*${separator}\d{3}|\d+)(?:[${decimal}]\d+)?`
    return new RegExp(
        String.raw`^(?<sign>[-−+]?)\s*(?<prefix>${UNIT})?\s*(?<innerSign>[-−+]?)\s*` +
            String.raw`(?<digits>${digits})\s*(?<scale>(?:${SCALE.replace(/[a-z]/g, (c) => `[${c}${c.toUpperCase()}]`)})(?![A-Za-z]))?\s*(?<suffix>${UNIT})?$`,
        'u',
    )
}

function parseAmount(text: string, pattern: RegExp, decimal: string): Amount | null {
    const inParentheses = /^\((.+)\)$/.exec(text)
    const groups = pattern.exec(inParentheses?.[1] ?? text)?.groups
    if (!groups) return null
    const digits = groups.digits
        .split(decimal)
        .map((part) => part.replace(/\D/g, ''))
        .join('.')
    const negative = inParentheses || /[-−]/.test(groups.sign + groups.innerSign)
    const value = Number(digits) * (SCALES[groups.scale?.toLowerCase()] ?? 1)
    return { value: negative ? -value : value, unit: groups.prefix ?? groups.suffix ?? '' }
}

function parseColumn(
    texts: string[],
    pattern: RegExp,
    decimal: string,
): Map<string, number> | null {
    const amounts = new Map<string, number>()
    const units = new Set<string>()
    for (const text of texts) {
        const amount = parseAmount(text, pattern, decimal)
        if (!amount) return null
        amounts.set(text, amount.value)
        if (amount.unit) units.add(amount.unit)
    }
    // Amounts in different currencies have no order without exchange rates.
    return units.size > 1 ? null : amounts
}

/**
 * Returns what each cell of a column sorts by. When every cell holds an amount such as
 * "$1,237,000", "€1.2M" or "(500)", that is its number. Otherwise it is the cell itself.
 */
export function sortValues(
    cells: (TableCell | undefined)[],
): (cell: TableCell | undefined) => TableCell | undefined {
    const texts = cells
        .filter((cell) => typeof cell === 'string')
        .map((cell) => cell.trim())
        .filter((text) => !BLANK.test(text))
    if (texts.length === 0 || cells.some((cell) => typeof cell === 'boolean')) return (cell) => cell
    const amounts =
        parseColumn(texts, WITH_DOT_DECIMALS, '.') ?? parseColumn(texts, WITH_COMMA_DECIMALS, ',')
    if (!amounts) return (cell) => cell
    return (cell) =>
        typeof cell === 'string' ? (amounts.get(cell.trim()) ?? Number.NEGATIVE_INFINITY) : cell
}
