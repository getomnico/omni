import { describe, expect, it } from 'vitest'
import { sortValues } from './sort'

function values(cells: Parameters<typeof sortValues>[0]) {
    return cells.map(sortValues(cells))
}

describe('sortValues', () => {
    it.each([
        ['thousands separators', ['$895,000', '$1,237,000', '$90.50'], [895000, 1237000, 90.5]],
        ['Indian grouping', ['₹12,37,000', '₹8,95,000'], [1237000, 895000]],
        ['suffixes', ['$950K', '$1.2M', '$3bn', '$400'], [950e3, 1.2e6, 3e9, 400]],
        [
            'negative amounts',
            ['-$500', '$-20', '($1,200)', '−$3', '$10'],
            [-500, -20, -1200, -3, 10],
        ],
        ['comma decimals', ['€1.237.000,50', '€895.000', '€90,25'], [1237000.5, 895000, 90.25]],
        ['units after the number', ['1 200 kr', '950 kr'], [1200, 950]],
        ['currency codes', ['USD 1,000', 'USD 90'], [1000, 90]],
        ['prefixed symbols', ['R$ 1,000', 'R$ 90'], [1000, 90]],
        ['percentages', ['12.5%', '-3%', '100%'], [12.5, -3, 100]],
        ['numbers mixed with text', [1500, '$2,000', null], [1500, 2000, null]],
        ['placeholders', ['$5', '—', 'N/A'], [5, -Infinity, -Infinity]],
    ])('reads %s', (_, cells, expected) => {
        expect(values(cells)).toEqual(expected)
    })

    it.each([
        ['dates', ['2026-01-05', '2025-12-31']],
        ['codes', ['100', '100A', '101']],
        ['versions', ['1.2.3', '1.10.0']],
        ['names', ['Q1 2026', 'Acme']],
        ['different currencies', ['$100', '¥9,000']],
        ['other units', ['5 MB', '2 GB']],
        ['booleans', [true, '$5']],
    ])('leaves %s as they are', (_, cells) => {
        expect(values(cells)).toEqual(cells)
    })
})
