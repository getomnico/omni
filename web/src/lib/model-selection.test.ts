import { describe, expect, it } from 'vitest'
import { AUTO_MODEL_ID, imageSupportFor } from './model-selection'

const model = (
    id: string,
    supportsVision: boolean | null,
    routingTier: string | null = 'balanced',
) => ({ id, displayName: id, supportsVision, routing: { routingTier } })

describe('imageSupportFor', () => {
    it('follows the picked model', () => {
        const models = [model('a', true), model('b', false), model('c', null)]
        expect(imageSupportFor(models, 'a')).toBe(true)
        expect(imageSupportFor(models, 'b')).toBe(false)
        expect(imageSupportFor(models, 'c')).toBeNull()
        expect(imageSupportFor(models, 'missing')).toBeNull()
    })

    it('lets Auto take images when any rated model reads them', () => {
        expect(imageSupportFor([model('a', false), model('b', true)], AUTO_MODEL_ID)).toBe(true)
    })

    it('ignores unrated models for Auto', () => {
        const models = [model('a', false), model('b', true, null)]
        expect(imageSupportFor(models, AUTO_MODEL_ID)).toBe(false)
    })

    it('is unknown for Auto when the AI service gave no answer', () => {
        expect(imageSupportFor([model('a', null)], AUTO_MODEL_ID)).toBeNull()
        expect(imageSupportFor([], AUTO_MODEL_ID)).toBeNull()
    })
})
