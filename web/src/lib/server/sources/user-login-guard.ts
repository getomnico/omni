import { error } from '@sveltejs/kit'
import { hasUserLogin } from '$lib/user-login'

/** Refuses everybody but the owner, admins included, for a source with the owner's own login. */
export function requireOwnerOfUserLogin(
    user: { id: string },
    source: { createdBy: string; config: unknown },
): void {
    if (hasUserLogin(source) && source.createdBy !== user.id) {
        throw error(403, 'Only its owner can change this connection')
    }
}
