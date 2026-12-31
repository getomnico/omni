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
