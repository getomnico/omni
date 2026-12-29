<script lang="ts">
    import { ConnectorSheet, Field, Section } from '$lib/components/app'
    import notionLogo from '$lib/images/icons/notion.svg'
    import { Input } from '$lib/components/ui/input'
    import { AuthType } from '$lib/types'
    import { toast } from 'svelte-sonner'

    interface Props {
        open: boolean
        onSuccess?: () => void
        onCancel?: () => void
    }

    let { open = false, onSuccess, onCancel }: Props = $props()

    let token = $state('')
    let isSubmitting = $state(false)

    async function handleSubmit() {
        isSubmitting = true
        try {
            if (!token.trim()) {
                throw new Error('Integration token is required')
            }

            const sourceResponse = await fetch('/api/sources', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    scope: 'org',
                    name: 'Notion',
                    sourceType: 'notion',
                    config: {},
                }),
            })

            if (!sourceResponse.ok) {
                throw new Error('Failed to create Notion source')
            }

            const source = await sourceResponse.json()

            const credentialsResponse = await fetch('/api/service-credentials', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    sourceId: source.id,
                    activate: true,
                    provider: 'notion',
                    authType: AuthType.API_KEY,
                    credentials: { token },
                }),
            })

            if (!credentialsResponse.ok) {
                throw new Error('Failed to create Notion service credentials')
            }

            toast.success('Notion added')

            token = ''

            if (onSuccess) {
                onSuccess()
            }
        } catch (error: any) {
            console.error('Error setting up Notion:', error)
            toast.error(error.message || 'Failed to set up Notion')
        } finally {
            isSubmitting = false
        }
    }

    function handleCancel() {
        token = ''
        if (onCancel) {
            onCancel()
        }
    }
</script>

<ConnectorSheet
    {open}
    title="Add Notion"
    logo={notionLogo}
    submitLabel="Add source"
    submitting={isSubmitting}
    onSubmit={handleSubmit}
    onCancel={handleCancel}>
    <Section title="1. Create an integration">
        <div class="text-muted-foreground space-y-3 text-sm">
            <p>
                Create an internal integration at <a
                    href="https://www.notion.so/profile/integrations"
                    target="_blank"
                    rel="noreferrer"
                    class="text-link hover:underline">notion.so/profile/integrations</a
                >.
            </p>
            <ul class="list-disc space-y-2 pl-5">
                <li>
                    Integrations only see pages you share with them. Open each top-level page or
                    teamspace you want indexed and add the integration through
                    <span class="text-foreground font-medium">Add connections</span>. Sharing
                    carries over to child pages.
                </li>
                <li>
                    On the integration's capabilities page, enable
                    <span class="text-foreground font-medium">Read content</span> and, under
                    <span class="text-foreground font-medium">User capabilities</span>, select
                    <span class="text-foreground font-medium"
                        >User information with email addresses</span
                    >. Without it, listing workspace members returns 403 and group membership stays
                    empty.
                </li>
            </ul>
        </div>
    </Section>
    <Section title="2. Paste credentials">
        <Field label="Integration token" id="notion-token">
            {#snippet children({ describedBy, invalid })}
                <Input
                    id="notion-token"
                    bind:value={token}
                    placeholder="ntn_..."
                    type="password"
                    autocomplete="off"
                    aria-describedby={describedBy}
                    aria-invalid={invalid}
                    required />
            {/snippet}
        </Field>
    </Section>
</ConnectorSheet>
