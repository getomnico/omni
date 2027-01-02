/// Connecting an app with a login of the app itself, such as a username and a password. The
/// connector describes the form, and an admin lists the servers that users may connect to.

/** As the connector's manifest declares it. */
export interface UserLogin {
    provider: string
    auth_type: string
    server: { key: string; placeholder: string }
    fields: UserLoginField[]
    check_action: string
    docs_url: string | null
    replaced_by_org_source: boolean
}

export interface UserLoginField {
    key: string
    label: string
    secret: boolean
    help: string | null
}

/** What an admin chose for one connector. */
export interface UserLoginSettings {
    enabled: boolean
    servers: string[]
}

/** What the connect form needs. */
export interface UserLoginForm {
    connectorId: string
    name: string
    servers: string[]
    fields: UserLoginField[]
    docsUrl: string | null
}

/** One connector on the admin page. */
export interface UserLoginSettingsRow extends UserLoginSettings {
    id: string
    name: string
    serverPlaceholder: string
}

/** The saved form of a server address, or null when it isn't one. */
export function normalizeServerUrl(value: string): string | null {
    const text = value.trim()
    if (!URL.canParse(text)) return null
    const url = new URL(text)
    if (url.protocol !== 'https:' && url.protocol !== 'http:') return null
    if (url.username || url.password || url.search || url.hash) return null
    return `${url.origin}${url.pathname}`.replace(/\/+$/, '')
}

/**
 * The source setting that tells the connector manager that only the owner may find the documents.
 * Only the server writes it, when the owner connects.
 */
export const USER_LOGIN_MARKER = 'user_login'

export function hasUserLogin(source: { config: unknown }): boolean {
    return (
        typeof source.config === 'object' &&
        source.config !== null &&
        USER_LOGIN_MARKER in source.config
    )
}

/** Settings and errors of such a source can name accounts and folders, which are the owner's. */
export function seesSourceDetails(
    user: { id: string; role: string },
    source: { createdBy: string; config: unknown },
): boolean {
    return source.createdBy === user.id || (user.role === 'admin' && !hasUserLogin(source))
}

/** Names the secrets in a menu, such as "Change app password". */
export function changeLoginLabel(fields: UserLoginField[]): string {
    const secrets = fields.filter((field) => field.secret)
    if (secrets.length !== 1) return 'Change login'
    const { label } = secrets[0]
    const isAcronym = /^[A-Z]{2}/.test(label)
    return `Change ${isAcronym ? label : label[0].toLowerCase() + label.slice(1)}`
}
