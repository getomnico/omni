import { error, type ServerLoad } from '@sveltejs/kit'

// Uses ServerLoad rather than ./$types so the fixture also type-checks where it is stored.
export const load: ServerLoad = async ({ locals }) => {
    if (!locals.user) {
        error(401, 'Unauthorized')
    }
    return { userEmail: locals.user.email }
}
