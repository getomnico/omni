<script lang="ts">
    import { ConnectorSheet, Field, Section } from '$lib/components/app'
    import linearLogo from '$lib/images/icons/linear.svg'
    import { Input } from '$lib/components/ui/input'
    import { AuthType } from '$lib/types'
    import { toast } from 'svelte-sonner'

    interface Props {
        open: boolean
        onSuccess?: () => void
        onCancel?: () => void
    }

    let { open = false, onSuccess, onCancel }: Props = $props()

    let apiKey = $state('')
    let isSubmitting = $state(false)

    async function handleSubmit() {
        isSubmitting = true
        try {
            if (!apiKey.trim()) {
                throw new Error('API key is required')
            }

            const sourceResponse = await fetch('/api/sources', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    scope: 'org',
                    name: 'Linear',
                    sourceType: 'linear',
                    config: {},
                }),
            })

            if (!sourceResponse.ok) {
                throw new Error('Failed to create Linear source')
            }

            const source = await sourceResponse.json()

            const credentialsResponse = await fetch('/api/service-credentials', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    sourceId: source.id,
                    activate: true,
                    provider: 'linear',
                    authType: AuthType.API_KEY,
                    credentials: { api_key: apiKey },
                }),
            })

            if (!credentialsResponse.ok) {
                throw new Error('Failed to create Linear service credentials')
            }

            toast.success('Linear added')

            apiKey = ''

            if (onSuccess) {
                onSuccess()
            }
        } catch (error: any) {
            console.error('Error setting up Linear:', error)
            toast.error(error.message || 'Failed to set up Linear')
        } finally {
            isSubmitting = false
        }
    }

    function handleCancel() {
        apiKey = ''
        if (onCancel) {
            onCancel()
        }
    }
</script>

<ConnectorSheet
    {open}
    title="Add Linear"
    logo={linearLogo}
    description="Indexes issues, projects and documents."
    submitLabel="Add source"
    submitting={isSubmitting}
    onSubmit={handleSubmit}
    onCancel={handleCancel}>
    <Section title="1. Create an API key">
        <p class="text-muted-foreground text-sm">
            Create a personal API key in <a
                href="https://linear.app/settings/api"
                target="_blank"
                rel="noreferrer"
                class="text-link hover:underline">Linear API settings</a
            >.
        </p>
    </Section>
    <Section title="2. Paste credentials">
        <Field label="API key" id="api-key">
            {#snippet children({ describedBy })}
                <Input
                    id="api-key"
                    bind:value={apiKey}
                    placeholder="lin_api_..."
                    type="password"
                    autocomplete="off"
                    aria-describedby={describedBy}
                    required />
            {/snippet}
        </Field>
    </Section>
</ConnectorSheet>
