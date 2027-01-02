<script lang="ts">
    import { ConnectorSheet, Field, Section } from '$lib/components/app'
    import paperlessLogo from '$lib/images/icons/paperless.svg'
    import { Input } from '$lib/components/ui/input'
    import { AuthType, ServiceProvider, SourceType } from '$lib/types'
    import { toast } from 'svelte-sonner'

    interface Props {
        open: boolean
        onSuccess?: () => void
        onCancel?: () => void
    }

    let { open = false, onSuccess, onCancel }: Props = $props()

    let sourceName = $state('Paperless-ngx')
    let baseUrl = $state('')
    let apiKey = $state('')

    let isSubmitting = $state(false)

    async function handleSubmit() {
        if (!baseUrl.trim()) {
            toast.error('Paperless-ngx URL is required')
            return
        }
        if (!apiKey.trim()) {
            toast.error('API key is required')
            return
        }

        isSubmitting = true

        try {
            const config = {
                base_url: baseUrl.trim().replace(/\/$/, ''),
                sync_enabled: true,
            }

            const sourceResponse = await fetch('/api/sources', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    scope: 'org',
                    name: sourceName.trim() || 'Paperless-ngx',
                    sourceType: SourceType.PAPERLESS_NGX,
                    config,
                }),
            })

            if (!sourceResponse.ok) {
                const text = await sourceResponse.text()
                throw new Error(`Failed to create Paperless-ngx source: ${text}`)
            }

            const source = await sourceResponse.json()

            const credentialsResponse = await fetch('/api/service-credentials', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    sourceId: source.id,
                    activate: true,
                    provider: ServiceProvider.PAPERLESS_NGX,
                    authType: AuthType.API_KEY,
                    credentials: { api_key: apiKey.trim() },
                }),
            })

            if (!credentialsResponse.ok) {
                const text = await credentialsResponse.text()
                throw new Error(`Failed to save API key: ${text}`)
            }

            toast.success('Paperless-ngx added')
            resetForm()

            if (onSuccess) {
                onSuccess()
            }
        } catch (err: any) {
            console.error('Error setting up Paperless-ngx:', err)
            toast.error(err.message || 'Failed to connect Paperless-ngx')
        } finally {
            isSubmitting = false
        }
    }

    function resetForm() {
        sourceName = 'Paperless-ngx'
        baseUrl = ''
        apiKey = ''
    }

    function handleCancel() {
        resetForm()
        if (onCancel) {
            onCancel()
        }
    }
</script>

<ConnectorSheet
    {open}
    title="Add Paperless-ngx"
    logo={paperlessLogo}
    description="Indexes documents and their OCR content from your paperless-ngx instance. Credentials are stored encrypted."
    submitLabel="Add source"
    submitting={isSubmitting}
    onSubmit={handleSubmit}
    onCancel={handleCancel}>
    <Section title="1. Connect your instance">
        <div class="space-y-4">
            <Field label="Source name" id="paperless-name">
                {#snippet children({ describedBy, invalid })}
                    <Input
                        id="paperless-name"
                        bind:value={sourceName}
                        placeholder="e.g. Home documents"
                        disabled={isSubmitting}
                        aria-describedby={describedBy}
                        aria-invalid={invalid} />
                {/snippet}
            </Field>
            <Field
                label="Paperless-ngx URL"
                id="paperless-url"
                help="The base URL of your instance, without a trailing slash.">
                {#snippet children({ describedBy, invalid })}
                    <Input
                        id="paperless-url"
                        bind:value={baseUrl}
                        placeholder="https://paperless.example.com"
                        disabled={isSubmitting}
                        aria-describedby={describedBy}
                        aria-invalid={invalid}
                        required />
                {/snippet}
            </Field>
        </div>
    </Section>
    <Section title="2. Paste credentials">
        <Field
            label="API key"
            id="paperless-key"
            help="Generate an API token in paperless-ngx under Settings, API. Its user needs permission to view users, documents, tags, correspondents, document types, storage paths and custom fields.">
            {#snippet children({ describedBy, invalid })}
                <Input
                    id="paperless-key"
                    type="password"
                    bind:value={apiKey}
                    placeholder="Your paperless-ngx API token"
                    autocomplete="off"
                    disabled={isSubmitting}
                    aria-describedby={describedBy}
                    aria-invalid={invalid}
                    required />
            {/snippet}
        </Field>
    </Section>
</ConnectorSheet>
