import type { UserLoginForm } from '$lib/user-login'

/** A connector someone can still connect their own account to. */
export interface PersonalConnectorOffer {
    id: string
    name: string
    description: string
    /** The connector's container is up. */
    running: boolean
    connectableSourceTypes: string[]
    /** Source types an org-wide source already covers for this person. */
    coveredSourceTypes: string[]
    connectedSourceTypes: string[]
    /** The form to connect with, or null for a connector that uses OAuth. */
    userLogin: UserLoginForm | null
}

/** An app the organization already connected for this person. */
export interface OrgProvidedApp {
    id: string
    name: string
    description: string | undefined
    sourceType: string
    /** The organization's sources behind this app. */
    sourceIds: string[]
}
