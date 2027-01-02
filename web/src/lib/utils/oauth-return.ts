/**
 * Where the OAuth done page sends the user back to when the connect flow ran
 * in the chat's own tab because the browser blocked the popup.
 */
export const OAUTH_RETURN_KEY = 'omni:oauth-return'

/** `notice` value in the return address when a sign-in to read only replaced one that could write. */
export const READ_ONLY_NOTICE = 'read_only'
export function withReadOnlyNotice(path: string): string {
    return `${path}${path.includes('?') ? '&' : '?'}notice=${READ_ONLY_NOTICE}`
}

export const READ_ONLY_MESSAGE =
    'You signed in to read only. Omni will ask you again before it makes changes.'
