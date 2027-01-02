<script lang="ts">
    import { ConnectorSheet, Field, Section } from '$lib/components/app'
    import atlassianLogo from '$lib/images/icons/atlassian.svg'
    import { Input } from '$lib/components/ui/input'
    import { AuthType, type ConfluenceSourceConfig, type JiraSourceConfig } from '$lib/types'
    import { toast } from 'svelte-sonner'
    import { z } from 'zod'

    const credentialCheckSchema = z.object({
        result: z.discriminatedUnion('authenticated', [
            z.object({ authenticated: z.literal(true) }),
            z.object({
                authenticated: z.literal(false),
                rejected: z.enum([
                    'service_account_token',
                    'organization_key',
                    'jira_administration',
                ]),
            }),
        ]),
    })

    const rejectionMessages = {
        service_account_token:
            "Atlassian didn't accept the service account token. Check the domain and the token.",
        organization_key:
            "Atlassian didn't accept the organization API key. Check the ID, the key and its scope.",
        jira_administration:
            "The service account can't read who uses Jira. Make it a Jira administrator and check the token's scopes.",
    }

    interface Props {
        open: boolean
        onSuccess?: () => void
        onCancel?: () => void
    }

    let { open = false, onSuccess, onCancel }: Props = $props()

    let domain = $state('')
    let saToken = $state('')
    let orgId = $state('')
    let orgAdminApiKey = $state('')
    let isSubmitting = $state(false)

    function reset() {
        domain = ''
        saToken = ''
        orgId = ''
        orgAdminApiKey = ''
    }

    function normalizedDomain(): string {
        // Strip scheme + trailing slash so we always store the bare host.
        let d = domain.trim()
        d = d.replace(/^https?:\/\//, '').replace(/\/+$/, '')
        return d
    }

    /** Returns what is wrong with the credentials, or null if Atlassian accepts them. */
    async function findCredentialProblem(sourceId: string): Promise<string | null> {
        const unclear =
            "Omni couldn't check these credentials with Atlassian. Check the domain, then try again."
        try {
            const response = await fetch(`/api/sources/${sourceId}/action`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ action: 'validate_credentials', params: {} }),
            })
            if (!response.ok) return unclear
            const check = credentialCheckSchema.parse(await response.json()).result
            if (check.authenticated) return null
            return rejectionMessages[check.rejected]
        } catch {
            return unclear
        }
    }

    async function handleSubmit() {
        isSubmitting = true
        try {
            if (!domain.trim()) {
                throw new Error('Atlassian domain is required')
            }
            if (!saToken.trim()) {
                throw new Error('Service account token is required')
            }
            if (
                (orgId.trim() && !orgAdminApiKey.trim()) ||
                (!orgId.trim() && orgAdminApiKey.trim())
            ) {
                throw new Error(
                    'Organization ID and Organization API Key must be provided together',
                )
            }

            const credentials: Record<string, string> = {
                sa_token: saToken.trim(),
            }
            const credentialConfig: Record<string, string> = {
                domain: normalizedDomain(),
            }
            if (orgId.trim() && orgAdminApiKey.trim()) {
                credentials.org_admin_api_key = orgAdminApiKey.trim()
                credentialConfig.org_id = orgId.trim()
            }

            const authType = AuthType.API_KEY
            const provider = 'atlassian'

            // Create Confluence source (per-source config holds only filter prefs).
            const confluenceConfig: ConfluenceSourceConfig = {}
            const confluenceSourceResponse = await fetch('/api/sources', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    scope: 'org',
                    name: 'Confluence',
                    sourceType: 'confluence',
                    config: confluenceConfig,
                }),
            })

            if (!confluenceSourceResponse.ok) {
                throw new Error('Failed to create Confluence source')
            }

            const confluenceSource = await confluenceSourceResponse.json()

            const confluenceCredentialsResponse = await fetch('/api/service-credentials', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    sourceId: confluenceSource.id,
                    provider: provider,
                    authType: authType,
                    principalEmail: null,
                    credentials: credentials,
                    config: credentialConfig,
                }),
            })

            if (!confluenceCredentialsResponse.ok) {
                throw new Error('Failed to create Confluence service credentials')
            }

            const problem = await findCredentialProblem(confluenceSource.id)
            if (problem) {
                const removed = await fetch(`/api/sources/${confluenceSource.id}`, {
                    method: 'DELETE',
                })
                throw new Error(
                    removed.ok
                        ? problem
                        : `${problem} Remove the Confluence source before you try again.`,
                )
            }

            const jiraConfig: JiraSourceConfig = {}
            const jiraSourceResponse = await fetch('/api/sources', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    scope: 'org',
                    name: 'JIRA',
                    sourceType: 'jira',
                    config: jiraConfig,
                }),
            })

            if (!jiraSourceResponse.ok) {
                throw new Error('Failed to create JIRA source')
            }

            const jiraSource = await jiraSourceResponse.json()

            const jiraCredentialsResponse = await fetch('/api/service-credentials', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    sourceId: jiraSource.id,
                    provider: provider,
                    authType: authType,
                    principalEmail: null,
                    credentials: credentials,
                    config: credentialConfig,
                }),
            })

            if (!jiraCredentialsResponse.ok) {
                throw new Error('Failed to create JIRA service credentials')
            }

            toast.success('Atlassian added')
            reset()

            if (onSuccess) {
                onSuccess()
            }
        } catch (error: any) {
            console.error('Error setting up Atlassian:', error)
            toast.error(error.message || 'Failed to set up Atlassian')
        } finally {
            isSubmitting = false
        }
    }

    function handleCancel() {
        reset()
        if (onCancel) {
            onCancel()
        }
    }
</script>

<ConnectorSheet
    {open}
    title="Add Atlassian"
    logo={atlassianLogo}
    guide="atlassian"
    submitLabel="Add source"
    submitting={isSubmitting}
    onSubmit={handleSubmit}
    onCancel={handleCancel}>
    <Section title="1. Create a service account">
        <p class="text-muted-foreground text-sm">
            Create a service account at <a
                href="https://admin.atlassian.com/"
                target="_blank"
                rel="noreferrer"
                class="text-link hover:underline">admin.atlassian.com</a
            >. Make it a Jira administrator and give its token read scopes only.
        </p>
    </Section>
    <Section title="2. Paste credentials">
        <div class="space-y-4">
            <Field label="Atlassian domain" id="domain">
                {#snippet children({ describedBy })}
                    <Input
                        id="domain"
                        bind:value={domain}
                        placeholder="company.atlassian.net"
                        type="text"
                        aria-describedby={describedBy}
                        required />
                {/snippet}
            </Field>
            <Field label="Service account token" id="sa-token">
                {#snippet children({ describedBy })}
                    <Input
                        id="sa-token"
                        bind:value={saToken}
                        placeholder="ATSTT…"
                        type="password"
                        autocomplete="off"
                        aria-describedby={describedBy}
                        required />
                {/snippet}
            </Field>
            <Field
                label="Organization ID"
                id="org-id"
                optional
                help="Needed to match users who hide their email in Atlassian.">
                {#snippet children({ describedBy })}
                    <Input
                        id="org-id"
                        bind:value={orgId}
                        placeholder="UUID from admin.atlassian.com"
                        type="text"
                        aria-describedby={describedBy} />
                {/snippet}
            </Field>
            <Field
                label="Organization API key"
                id="org-admin-api-key"
                optional
                help="Needs the scope read:directories:admin.">
                {#snippet children({ describedBy })}
                    <Input
                        id="org-admin-api-key"
                        bind:value={orgAdminApiKey}
                        type="password"
                        autocomplete="off"
                        aria-describedby={describedBy} />
                {/snippet}
            </Field>
        </div>
    </Section>
</ConnectorSheet>
