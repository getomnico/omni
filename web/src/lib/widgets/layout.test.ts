import { describe, expect, it } from 'vitest'
import { categoryAxis, hasLongOption, metricsLayout } from './layout'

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

describe('categoryAxis', () => {
    const stages = ['Contract sent', 'Presentation scheduled', 'Decision maker bought in']

    it('leaves labels that fit alone', () => {
        const quarters = ['Q1', 'Q2', 'Q3', 'Q4']
        expect(categoryAxis(quarters, 500)).toMatchObject({ ticks: quarters, lines: 1 })
    })

    it('wraps between words when there is room', () => {
        const axis = categoryAxis(stages, 330)
        expect(axis).toMatchObject({ ticks: stages, maxLength: null, lines: 2 })
        expect(axis.wrapWidth).toBeCloseTo(102)
    })

    it('shortens labels when a word is too wide', () => {
        expect(categoryAxis(stages, 180)).toMatchObject({ wrapWidth: null, maxLength: 8 })
    })

    it('skips labels when there are too many categories', () => {
        const days = Array.from(
            { length: 30 },
            (_, i) => `2026-12-${String(i + 1).padStart(2, '0')}`,
        )
        const { ticks } = categoryAxis(days, 500)
        expect(ticks[0]).toBe('2026-12-01')
        expect(ticks.length * (10 * 6.5 + 8)).toBeLessThanOrEqual(500 + 73)
    })
})
