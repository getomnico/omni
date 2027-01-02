<script lang="ts">
    import { ConnectorSheet, Field, Section } from '$lib/components/app'
    import googleAdsLogo from '$lib/images/icons/google-ads.svg'
    import { openConnectorOAuth } from '$lib/oauth/connect'
    import { Input } from '$lib/components/ui/input'
    import { AuthType, ServiceProvider, SourceType, type GoogleAdsSourceConfig } from '$lib/types'
    import { toast } from 'svelte-sonner'
    import OAuthAppPrompt from '$lib/components/oauth-integrations/oauth-app-prompt.svelte'
    import type { OAuthAppStatus } from '$lib/types/oauth-app'

    interface Props {
        open: boolean
        oauthApp: OAuthAppStatus | null
        onSuccess?: () => void
        onCancel?: () => void
    }

    let { open = false, oauthApp, onCancel }: Props = $props()

    const canSignIn = $derived(oauthApp === null || oauthApp.state === 'ready')

    let sourceName = $state('Google Ads')
    let developerToken = $state('')
    let customerIds = $state('')
    let loginCustomerId = $state('')
    let isSubmitting = $state(false)

    function reset() {
        sourceName = 'Google Ads'
        developerToken = ''
        customerIds = ''
        loginCustomerId = ''
    }

    function parseCustomerIds(): string[] {
        return customerIds
            .split(/[\s,]+/)
            .map((id) => id.replace(/-/g, '').trim())
            .filter(Boolean)
    }

    async function handleSubmit() {
        isSubmitting = true
        try {
            const ids = parseCustomerIds()
            if (!developerToken.trim()) throw new Error('Developer token is required')
            if (ids.length === 0) throw new Error('At least one customer ID is required')

            const config: GoogleAdsSourceConfig = {
                customer_ids: ids,
                ...(loginCustomerId.trim()
                    ? { login_customer_id: loginCustomerId.replace(/-/g, '').trim() }
                    : {}),
                sync_enabled: true,
            }

            const sourceResponse = await fetch('/api/sources', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    scope: 'org',
                    name: sourceName.trim() || 'Google Ads',
                    sourceType: SourceType.GOOGLE_ADS,
                    config,
                }),
            })
            if (!sourceResponse.ok) throw new Error('Failed to create Google Ads source')
            const source = await sourceResponse.json()

            const credentialsResponse = await fetch('/api/service-credentials', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    sourceId: source.id,
                    provider: ServiceProvider.GOOGLE_ADS,
                    authType: AuthType.OAUTH,
                    credentials: {
                        developer_token: developerToken.trim(),
                    },
                    config: {},
                    triggerSync: false,
                }),
            })
            if (!credentialsResponse.ok) throw new Error('Failed to create Google Ads credentials')

            toast.success('Google Ads source created. Continue with Google to authorize access.')
            const returnTo = encodeURIComponent('/admin/settings/integrations?success=connected')
            void openConnectorOAuth(
                `/api/oauth/start?source_id=${source.id}&flow=org_source&return_to=${returnTo}`,
                (url) => (window.location.href = url),
            )
        } catch (error: any) {
            console.error('Error setting up Google Ads:', error)
            toast.error(error.message || 'Failed to set up Google Ads')
        } finally {
            isSubmitting = false
        }
    }

    function handleCancel() {
        reset()
        onCancel?.()
    }
</script>

<ConnectorSheet
    {open}
    title="Add Google Ads"
    logo={googleAdsLogo}
    description="Indexes account structure and enables live report actions. Performance metrics are fetched live, not synced into the index. After adding the source you continue with Google to authorize access."
    submitLabel="Add source"
    submitting={isSubmitting}
    hideFooter={!canSignIn}
    onSubmit={handleSubmit}
    onCancel={handleCancel}>
    <OAuthAppPrompt status={oauthApp} isAdmin>
        <Section title="1. Name the source">
            <Field label="Source name" id="google-ads-name">
                {#snippet children({ describedBy })}
                    <Input
                        id="google-ads-name"
                        bind:value={sourceName}
                        placeholder="Google Ads"
                        aria-describedby={describedBy} />
                {/snippet}
            </Field>
        </Section>
        <Section title="2. Enter account details">
            <div class="space-y-4">
                <Field
                    label="Developer token"
                    id="google-ads-developer-token"
                    help="Required by the Google Ads API. Configure production or basic access in Google Ads API Center.">
                    {#snippet children({ describedBy })}
                        <Input
                            id="google-ads-developer-token"
                            bind:value={developerToken}
                            type="password"
                            autocomplete="off"
                            aria-describedby={describedBy}
                            required />
                    {/snippet}
                </Field>
                <Field
                    label="Customer IDs"
                    id="google-ads-customer-ids"
                    help="Comma- or space-separated Google Ads customer IDs to index.">
                    {#snippet children({ describedBy })}
                        <Input
                            id="google-ads-customer-ids"
                            bind:value={customerIds}
                            placeholder="1234567890, 0987654321"
                            aria-describedby={describedBy}
                            required />
                    {/snippet}
                </Field>
                <Field
                    label="Manager or login customer ID"
                    id="google-ads-login-customer-id"
                    optional>
                    {#snippet children({ describedBy })}
                        <Input
                            id="google-ads-login-customer-id"
                            bind:value={loginCustomerId}
                            placeholder="1234567890"
                            aria-describedby={describedBy} />
                    {/snippet}
                </Field>
            </div>
        </Section>
    </OAuthAppPrompt>
</ConnectorSheet>
