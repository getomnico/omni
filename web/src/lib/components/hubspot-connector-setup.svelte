<script lang="ts">
    import { ConnectorSheet, Field, Section } from '$lib/components/app'
    import hubspotLogo from '$lib/images/icons/hubspot.svg'
    import { Input } from '$lib/components/ui/input'
    import { AuthType } from '$lib/types'
    import { toast } from 'svelte-sonner'

    interface Props {
        open: boolean
        onSuccess?: () => void
        onCancel?: () => void
    }

    let { open = false, onSuccess, onCancel }: Props = $props()

    const scopes = [
        'crm.objects.contacts.read',
        'crm.objects.companies.read',
        'crm.objects.deals.read',
        'crm.objects.tickets.read',
        'sales-email-read',
        'crm.objects.owners.read',
        'crm.objects.users.read',
        'settings.users.read',
    ]

    let accessToken = $state('')
    let isSubmitting = $state(false)

    async function handleSubmit() {
        isSubmitting = true
        try {
            if (!accessToken.trim()) {
                throw new Error('Service key is required')
            }

            if (!accessToken.startsWith('pat-')) {
                throw new Error('Service key must start with pat-')
            }

            const sourceResponse = await fetch('/api/sources', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    scope: 'org',
                    name: 'HubSpot',
                    sourceType: 'hubspot',
                    config: {},
                }),
            })

            if (!sourceResponse.ok) {
                throw new Error('Failed to create HubSpot source')
            }

            const source = await sourceResponse.json()

            const credentialsResponse = await fetch('/api/service-credentials', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    sourceId: source.id,
                    activate: true,
                    provider: 'hubspot',
                    authType: AuthType.BEARER_TOKEN,
                    credentials: { access_token: accessToken },
                }),
            })

            if (!credentialsResponse.ok) {
                throw new Error('Failed to create HubSpot service credentials')
            }

            toast.success('HubSpot added')

            accessToken = ''

            if (onSuccess) {
                onSuccess()
            }
        } catch (error: any) {
            console.error('Error setting up HubSpot:', error)
            toast.error(error.message || 'Failed to set up HubSpot')
        } finally {
            isSubmitting = false
        }
    }

    function handleCancel() {
        accessToken = ''
        if (onCancel) {
            onCancel()
        }
    }
</script>

<ConnectorSheet
    {open}
    title="Add HubSpot"
    logo={hubspotLogo}
    description="Uses a HubSpot service key."
    submitLabel="Add source"
    submitting={isSubmitting}
    onSubmit={handleSubmit}
    onCancel={handleCancel}>
    <Section title="1. Create a service key">
        <p class="text-muted-foreground text-sm">
            In HubSpot, open Development, then Keys, then Service keys, and create a key with these
            read-only scopes. Omni uses it only to sync.
        </p>
        <ul class="text-muted-foreground list-disc pl-5 text-sm">
            {#each scopes as scope}
                <li><code>{scope}</code></li>
            {/each}
        </ul>
    </Section>
    <Section title="2. Paste credentials">
        <Field label="Service key" id="access-token">
            {#snippet children({ describedBy })}
                <Input
                    id="access-token"
                    bind:value={accessToken}
                    placeholder="pat-na1-..."
                    type="password"
                    autocomplete="off"
                    aria-describedby={describedBy}
                    required />
            {/snippet}
        </Field>
    </Section>
</ConnectorSheet>
