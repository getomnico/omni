import type { ConnectorSetupInfo } from '$lib/connector-setup'
import type { LlmProviderType } from '$lib/llm-providers'

export const CORE_SETUP_STEP_IDS = {
    MODELS: 'models',
    APPS: 'apps',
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
    connectors: ConnectorSetupInfo[]
    connected: ConnectedApp[]
    googleDwdEnabled: boolean
    googleAdsOAuthConfigured: boolean
    oauthRedirectUri: string
}
