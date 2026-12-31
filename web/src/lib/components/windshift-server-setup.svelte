<script lang="ts">
    import { ConnectorSheet, Field, Section } from '$lib/components/app'
    import windshiftLogo from '$lib/images/icons/windshift.png'
    import { Input } from '$lib/components/ui/input'
    import { toast } from 'svelte-sonner'

    interface Props {
        open: boolean
        baseUrl?: string
        onSuccess?: () => void
        onCancel?: () => void
    }

    let { open = false, baseUrl = '', onSuccess, onCancel }: Props = $props()

    let isSubmitting = $state(false)

    function normalizeBaseUrl(value: string): string {
        return value.trim().replace(/\/+$/, '')
    }

    function validateBaseUrl(value: string): string | null {
        let url: URL
        try {
            url = new URL(value)
        } catch {
            return 'Windshift URL must be a valid URL'
        }
        if (url.protocol !== 'https:' && url.protocol !== 'http:') {
            return 'Windshift URL must use http or https'
        }
        if (url.username || url.password) {
            return 'Windshift URL must not include credentials'
        }
        if (url.hash) {
            return 'Windshift URL must not include a fragment'
        }
        return null
    }

    async function handleSubmit() {
        isSubmitting = true
        try {
            const trimmedBaseUrl = normalizeBaseUrl(baseUrl)
            if (!trimmedBaseUrl) {
                throw new Error('Windshift URL is required')
            }
            const baseUrlError = validateBaseUrl(trimmedBaseUrl)
            if (baseUrlError) {
                throw new Error(baseUrlError)
            }

            const response = await fetch('/api/connector-configs', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    provider: 'windshift',
                    config: {
                        base_url: trimmedBaseUrl,
                    },
                }),
            })

            if (!response.ok) {
                let message = 'Failed to save Windshift server configuration'
                try {
                    const body = await response.json()
                    if (typeof body?.message === 'string' && body.message) {
                        message = body.message
                    }
                } catch {
                    // Non-JSON error body; keep the generic message
                }
                throw new Error(message)
            }

            toast.success('Windshift server configuration saved')

            baseUrl = ''

            if (onSuccess) {
                onSuccess()
            }
        } catch (error: any) {
            console.error('Error saving Windshift server configuration:', error)
            toast.error(error.message || 'Failed to save Windshift server configuration')
        } finally {
            isSubmitting = false
        }
    }

    function handleCancel() {
        baseUrl = ''
        if (onCancel) {
            onCancel()
        }
    }
</script>

<ConnectorSheet
    {open}
    title="Configure Windshift server"
    logo={windshiftLogo}
    description="Point Omni at your Windshift instance. Users can then connect Windshift from My integrations. The connector uses this URL for OAuth, sync and MCP actions."
    submitLabel="Save"
    submitting={isSubmitting}
    onSubmit={handleSubmit}
    onCancel={handleCancel}>
    <Section title="1. Enter the server URL">
        <div class="space-y-4">
            <Field
                label="Windshift URL"
                id="windshift-base-url"
                help="Must be reachable from the user's browser for OAuth consent, resource binding and document links. Include a context path if Windshift is served under one.">
                {#snippet children({ describedBy, invalid })}
                    <Input
                        id="windshift-base-url"
                        bind:value={baseUrl}
                        placeholder="https://windshift.example.com"
                        aria-describedby={describedBy}
                        aria-invalid={invalid}
                        required />
                {/snippet}
            </Field>
            <p class="text-muted-foreground text-sm">
                The URL is checked against SSRF: only publicly routable http(s) addresses are
                accepted, and loopback and private-network addresses are rejected. To send
                server-to-server traffic (token exchange, sync, MCP) over a private network instead,
                set the WINDSHIFT_INTERNAL_BASE_URL environment variable on the connector container.
            </p>
        </div>
    </Section>
</ConnectorSheet>
