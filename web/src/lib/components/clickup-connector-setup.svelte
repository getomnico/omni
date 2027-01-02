<script lang="ts">
    import { ConnectorSheet, Field, Section } from '$lib/components/app'
    import clickupLogo from '$lib/images/icons/clickup.svg'
    import { Input } from '$lib/components/ui/input'
    import { Checkbox } from '$lib/components/ui/checkbox'
    import { AuthType } from '$lib/types'
    import { toast } from 'svelte-sonner'

    interface Props {
        open: boolean
        onSuccess?: () => void
        onCancel?: () => void
    }

    let { open = false, onSuccess, onCancel }: Props = $props()

    let token = $state('')
    let includeDocs = $state(true)
    let isSubmitting = $state(false)

    async function handleSubmit() {
        isSubmitting = true
        try {
            if (!token.trim()) {
                throw new Error('API token is required')
            }

            const sourceResponse = await fetch('/api/sources', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    scope: 'org',
                    name: 'ClickUp',
                    sourceType: 'clickup',
                    config: { include_docs: includeDocs },
                }),
            })

            if (!sourceResponse.ok) {
                throw new Error('Failed to create ClickUp source')
            }

            const source = await sourceResponse.json()

            const credentialsResponse = await fetch('/api/service-credentials', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    sourceId: source.id,
                    provider: 'clickup',
                    authType: AuthType.API_KEY,
                    credentials: { token },
                }),
            })

            if (!credentialsResponse.ok) {
                throw new Error('Failed to create ClickUp service credentials')
            }

            const validateResponse = await fetch(`/api/sources/${source.id}/action`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ action: 'validate_credentials', params: {} }),
            })
            // A check that can't run keeps the source, which is already saved. The first sync
            // reports the problem.
            let rejected = false
            try {
                const validateResponse = await fetch(`/api/sources/${source.id}/action`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ action: 'validate_credentials', params: {} }),
                })
                if (validateResponse.ok) {
                    const validation = await validateResponse.json()
                    rejected = validation.result.authenticated === false
                }
            } catch (error) {
                console.warn('Could not check the ClickUp token:', error)
            }
            if (rejected) {
                await fetch(`/api/sources/${source.id}`, { method: 'DELETE' })
                throw new Error("ClickUp didn't accept this API token.")
            }

            toast.success('ClickUp added')

            token = ''
            includeDocs = true

            if (onSuccess) {
                onSuccess()
            }
        } catch (error: any) {
            console.error('Error setting up ClickUp:', error)
            toast.error(error.message || 'Failed to set up ClickUp')
        } finally {
            isSubmitting = false
        }
    }

    function handleCancel() {
        token = ''
        includeDocs = true
        if (onCancel) {
            onCancel()
        }
    }
</script>

<ConnectorSheet
    {open}
    title="Add ClickUp"
    logo={clickupLogo}
    submitLabel="Add source"
    submitting={isSubmitting}
    onSubmit={handleSubmit}
    onCancel={handleCancel}>
    <Section title="1. Get an API token">
        <p class="text-muted-foreground text-sm">
            Copy your personal API token from ClickUp under <a
                href="https://app.clickup.com/settings/apps"
                target="_blank"
                rel="noreferrer"
                class="text-link hover:underline">Settings, Apps</a
            >.
        </p>
    </Section>
    <Section title="2. Paste credentials">
        <div class="space-y-4">
            <Field label="API token" id="clickup-token">
                {#snippet children({ describedBy })}
                    <Input
                        id="clickup-token"
                        bind:value={token}
                        placeholder="pk_..."
                        type="password"
                        autocomplete="off"
                        aria-describedby={describedBy}
                        required />
                {/snippet}
            </Field>
            <div class="flex items-start gap-2">
                <Checkbox id="include-docs" bind:checked={includeDocs} class="mt-0.5" />
                <div class="flex flex-col gap-1">
                    <label for="include-docs" class="text-sm font-medium">Include docs</label>
                    <p class="text-muted-foreground text-sm">
                        Only the doc's creator and the token owner can find it.
                    </p>
                </div>
            </div>
        </div>
    </Section>
</ConnectorSheet>
