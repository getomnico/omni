export type OAuthAppStatus =
    | { state: 'ready' }
    | { state: 'missing'; provider: string }
    | { state: 'check_failed' }
