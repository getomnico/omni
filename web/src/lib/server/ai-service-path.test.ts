import { describe, expect, it } from 'vitest'
import { encodeUpstreamPath } from './ai-service-path.js'

describe('encodeUpstreamPath', () => {
    it.each(['../../../models', 'a/../../b', '..', '.', 'a//b', '/a', '', '..\\..\\models'])(
        'refuses %j',
        (path) => expect(encodeUpstreamPath(path)).toBeNull(),
    )

    it.each([
        ['report.html', 'report.html'],
        ['out/Q3 chart.png', 'out/Q3%20chart.png'],
        ['a?user_id=1#x', 'a%3Fuser_id%3D1%23x'],
        ['%2e%2e/models', '%252e%252e/models'],
        ['..notes/a..b.txt', '..notes/a..b.txt'],
    ])('keeps %j under its prefix', (path, encoded) => {
        expect(encodeUpstreamPath(path)).toBe(encoded)
        const url = new URL(`http://ai/chat/1/artifacts/${encoded}`)
        expect(url.pathname.startsWith('/chat/1/artifacts/')).toBe(true)
        expect(url.search).toBe('')
    })
})
