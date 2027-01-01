import type { FieldOption, MetricsElement } from './schema'

const LONG_OPTION_LENGTH = 24

export function hasLongOption(options: FieldOption[]): boolean {
    return options.some((option) => option.label.length > LONG_OPTION_LENGTH)
}

const LONG_VALUE_LENGTH = 9

export type MetricsLayout = { columns: string; item: string; value: string }

/** Picks a column count that never strands a single metric on its own row. */
export function metricsLayout(items: MetricsElement['items']): MetricsLayout {
    const long = items.some((item) => item.value.length > LONG_VALUE_LENGTH)
    const value = long ? 'text-xl' : 'text-2xl'
    if (items.length === 1) return { columns: 'grid-cols-1', item: '', value }
    if (items.length === 2) return { columns: 'grid-cols-2', item: '', value }
    // In two columns, an odd last metric takes the whole row.
    if (items.length === 4 || items.length > 6) {
        return long
            ? { columns: 'grid-cols-2', item: 'last:odd:col-span-2', value }
            : {
                  columns: 'grid-cols-2 @2xl:grid-cols-4',
                  item: 'last:odd:col-span-2 @2xl:last:odd:col-span-1',
                  value,
              }
    }
    return {
        columns: 'grid-cols-2 @lg:grid-cols-3',
        item: 'last:odd:col-span-2 @lg:last:odd:col-span-1',
        value,
    }
}

const AXIS_CHAR_WIDTH = 6.5
const AXIS_LABEL_GAP = 8
const MIN_TRUNCATED_LENGTH = 6

export type CategoryAxis = {
    /** Labels to draw. Fewer than the categories when they can't all fit. */
    ticks: string[]
    wrapWidth: number | null
    maxLength: number | null
    lines: number
}

function countLines(label: string, length: number): number {
    let lines = 1
    let used = 0
    for (const word of label.split(' ')) {
        if (used > 0 && used + 1 + word.length > length) {
            lines += 1
            used = word.length
        } else {
            used += (used > 0 ? 1 : 0) + word.length
        }
    }
    return lines
}

/** Keeps the category labels under a chart from running into each other: wrap them if whole
 *  words fit, else shorten them, else label only some of the categories. */
export function categoryAxis(labels: string[], plotWidth: number): CategoryAxis {
    const oneLine = { ticks: labels, wrapWidth: null, maxLength: null, lines: 1 }
    if (labels.length === 0 || plotWidth <= 0) return oneLine
    const longest = Math.max(...labels.map((label) => label.length))
    const wrapWidth = plotWidth / labels.length - AXIS_LABEL_GAP
    const fits = Math.floor(wrapWidth / AXIS_CHAR_WIDTH)
    if (longest <= fits) return oneLine

    const longestWord = Math.max(
        ...labels.flatMap((label) => label.split(' ').map((word) => word.length)),
    )
    const lines = Math.max(...labels.map((label) => countLines(label, fits)))
    if (longestWord <= fits && lines <= 3) return { ...oneLine, wrapWidth, lines }
    if (fits >= MIN_TRUNCATED_LENGTH) return { ...oneLine, maxLength: fits }

    const shown = Math.min(longest, 12)
    const step = Math.ceil((shown * AXIS_CHAR_WIDTH + AXIS_LABEL_GAP) / (plotWidth / labels.length))
    return { ...oneLine, ticks: labels.filter((_, i) => i % step === 0), maxLength: shown }
}
