import { error } from '@sveltejs/kit'

/** Reads a JSON request body, answering 400 instead of 500 when it isn't JSON. */
export async function readJsonBody(request: Request): Promise<unknown> {
    try {
        return await request.json()
    } catch {
        throw error(400, 'Request body must be JSON')
    }
}
