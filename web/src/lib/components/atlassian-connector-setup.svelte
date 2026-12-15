<script lang="ts">
    import { ConnectorSheet, Field, Section } from '$lib/components/app'
    import atlassianLogo from '$lib/images/icons/atlassian.svg'
    import { Input } from '$lib/components/ui/input'
    import { AuthType, type ConfluenceSourceConfig, type JiraSourceConfig } from '$lib/types'
    import { toast } from 'svelte-sonner'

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

            toast.success('Atlassian connected successfully!')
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
    description="Adds Confluence and Jira using an Atlassian service account."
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
                class="text-link hover:underline">admin.atlassian.com</a> under Service accounts. Free
            orgs include 5. Grant it Confluence and Jira product access, and issue a token with read scopes
            for both products.
        </p>
    </Section>
    <Section title="2. Paste credentials">
        <div class="space-y-4">
            <Field
                label="Atlassian domain"
                id="domain"
                help="Your Atlassian site, such as company.atlassian.net.">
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
                help="Improves coverage for users with private email visibility. Requires Atlassian Guard. Provide it together with the organization API key.">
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
                help="Bearer token from admin.atlassian.com under API keys.">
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
