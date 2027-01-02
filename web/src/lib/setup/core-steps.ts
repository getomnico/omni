import type { ConnectorDeployment } from '$lib/connector-enablement'
import type { ConnectorSetupInfo } from '$lib/connector-setup'
import type { LlmProviderType } from '$lib/llm-providers'
import type { PersonalConnectorOffer } from '$lib/personal-connections'
import type { OAuthAppStatus } from '$lib/types/oauth-app'

export const CORE_SETUP_STEP_IDS = {
    MODELS: 'models',
    APPS: 'apps',
    INVITE: 'invite',
    ACCOUNTS: 'accounts',
} as const

export interface ModelsStepData {
    providers: {
        id: string
        name: string
        providerType: LlmProviderType
        modelCount: number
    }[]
    defaultModel: { displayName: string; providerName: string } | null
}

export type ConnectedAppSync =
    | { state: 'waiting' }
    | { state: 'running' }
    | { state: 'completed'; completedAt: Date; documentsProcessed: number | null }
    | { state: 'failed' }
    | { state: 'cancelled' }

export interface ConnectedApp {
    sourceId: string
    name: string
    /** The connector behind the source, for its logo. Null when it isn't registered. */
    connectorId: string | null
    sync: ConnectedAppSync
}

export interface AppsStepData {
    deployment: ConnectorDeployment
    connectors: ConnectorSetupInfo[]
    connected: (ConnectedApp & { canStart: boolean })[]
    googleDwdEnabled: boolean
    googleAdsOAuthApp: OAuthAppStatus | null
    oauthRedirectUri: string
}

export interface InviteStepData {
    /** The address people open to sign in. */
    appUrl: string
    /** True when Omni can email invites, so no temporary passwords are shown. */
    emailEnabled: boolean
}

export interface PersonalApp {
    sourceId: string
    name: string
    connectorId: string | null
    sync: ConnectedAppSync
    /** A personal Drive waits for its owner to pick folders before it syncs. */
    needsDriveFolders: boolean
}

export interface AccountsStepData {
    deployment: ConnectorDeployment
    isAdmin: boolean
    connected: PersonalApp[]
    available: PersonalConnectorOffer[]
}
