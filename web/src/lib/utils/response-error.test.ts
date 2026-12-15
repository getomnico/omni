import { describe, expect, it } from 'vitest'
import { responseErrorMessage } from './response-error'

function response(body: string, contentType = 'application/json'): Response {
    return new Response(body, { status: 400, headers: { 'content-type': contentType } })
}

describe('responseErrorMessage', () => {
    it('reads the error field of an API response', async () => {
        expect(await responseErrorMessage(response('{"error":"Name taken"}'), 'fallback')).toBe(
            'Name taken',
        )
    })

    it("reads the message field of SvelteKit's error()", async () => {
        expect(await responseErrorMessage(response('{"message":"Not found"}'), 'fallback')).toBe(
            'Not found',
        )
    })

    it('falls back when the body is not JSON', async () => {
        expect(
            await responseErrorMessage(response('<html>502</html>', 'text/html'), 'fallback'),
        ).toBe('fallback')
    })

    it('falls back when the JSON has no message', async () => {
        expect(await responseErrorMessage(response('{"error":42}'), 'fallback')).toBe('fallback')
    })
})
