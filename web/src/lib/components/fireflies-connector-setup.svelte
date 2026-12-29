<script lang="ts">
    import { ConnectorSheet, Field, Section } from '$lib/components/app'
    import firefliesLogo from '$lib/images/icons/fireflies.svg'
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
                    name: 'Fireflies',
                    sourceType: 'fireflies',
                    config: {},
                }),
            })

            if (!sourceResponse.ok) {
                throw new Error('Failed to create Fireflies source')
            }

            const source = await sourceResponse.json()

            const credentialsResponse = await fetch('/api/service-credentials', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    sourceId: source.id,
                    activate: true,
                    provider: 'fireflies',
                    authType: AuthType.API_KEY,
                    credentials: { api_key: apiKey },
                }),
            })

            if (!credentialsResponse.ok) {
                throw new Error('Failed to create Fireflies service credentials')
            }

            toast.success('Fireflies added')

            apiKey = ''

            if (onSuccess) {
                onSuccess()
            }
        } catch (error: any) {
            console.error('Error setting up Fireflies:', error)
            toast.error(error.message || 'Failed to set up Fireflies')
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
    title="Add Fireflies"
    logo={firefliesLogo}
    description="Indexes meeting transcripts, summaries and action items."
    submitLabel="Add source"
    submitting={isSubmitting}
    onSubmit={handleSubmit}
    onCancel={handleCancel}>
    <Section title="1. Get an API key">
        <p class="text-muted-foreground text-sm">
            Copy your API key from <a
                href="https://app.fireflies.ai/integrations/custom/fireflies"
                target="_blank"
                rel="noreferrer"
                class="text-link hover:underline">Fireflies integrations settings</a
            >.
        </p>
    </Section>
    <Section title="2. Paste credentials">
        <Field label="API key" id="api-key">
            {#snippet children({ describedBy })}
                <Input
                    id="api-key"
                    bind:value={apiKey}
                    placeholder="Your Fireflies API key"
                    type="password"
                    autocomplete="off"
                    aria-describedby={describedBy}
                    required />
            {/snippet}
        </Field>
    </Section>
</ConnectorSheet>
