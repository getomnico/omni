import { describe, expect, it } from 'vitest'
import { hasLongOption, metricsLayout } from './layout'

const metrics = (count: number, value = '$1.2M') =>
    Array.from({ length: count }, (_, i) => ({ label: `Metric ${i}`, value }))

describe('metricsLayout', () => {
    it.each([
        [3, 3],
        [4, 4],
        [5, 3],
        [6, 3],
        [7, 4],
        [8, 4],
    ])('lays %i metrics out in %i columns, with no metric alone on a row', (count, columns) => {
        expect(metricsLayout(metrics(count)).columns).toContain(`:grid-cols-${columns}`)
        expect(count % columns).not.toBe(1)
    })

    it('gives long values more room', () => {
        const layout = metricsLayout(metrics(4, '$1.10M / $1.68M'))
        expect(layout).toMatchObject({ columns: 'grid-cols-2', value: 'text-xl' })
    })
})

describe('hasLongOption', () => {
    it('is true once any option needs its own line', () => {
        const short = { value: 'pdf', label: 'PDF' }
        const long = { value: 'all', label: 'Everything in the current view' }
        expect(hasLongOption([short])).toBe(false)
        expect(hasLongOption([short, long])).toBe(true)
    })
})
