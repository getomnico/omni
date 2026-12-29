<script lang="ts">
    import { ConnectorSheet, Field, Section } from '$lib/components/app'
    import { Input } from '$lib/components/ui/input'
    import slackLogo from '$lib/images/icons/slack.svg'
    import { AuthType } from '$lib/types'
    import { toast } from 'svelte-sonner'

    interface Props {
        open: boolean
        onSuccess?: () => void
        onCancel?: () => void
    }

    let { open = false, onSuccess, onCancel }: Props = $props()

    let botToken = $state('')
    let appToken = $state('')
    let isSubmitting = $state(false)

    async function handleSubmit() {
        isSubmitting = true
        try {
            if (!botToken.trim()) {
                throw new Error('Bot token is required')
            }

            if (!botToken.startsWith('xoxb-')) {
                throw new Error('Bot token must start with xoxb-')
            }

            if (appToken.trim() && !appToken.startsWith('xapp-')) {
                throw new Error('App-Level Token must start with xapp-')
            }

            const sourceResponse = await fetch('/api/sources', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    scope: 'org',
                    name: 'Slack',
                    sourceType: 'slack',
                    config: {},
                }),
            })

            if (!sourceResponse.ok) {
                throw new Error('Failed to create Slack source')
            }

            const source = await sourceResponse.json()

            const credentialsResponse = await fetch('/api/service-credentials', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    sourceId: source.id,
                    activate: true,
                    provider: 'slack',
                    authType: AuthType.BOT_TOKEN,
                    credentials: {
                        bot_token: botToken,
                        ...(appToken.trim() ? { app_token: appToken } : {}),
                    },
                }),
            })

            if (!credentialsResponse.ok) {
                throw new Error('Failed to create Slack service credentials')
            }

            toast.success('Slack added')

            botToken = ''
            appToken = ''

            if (onSuccess) {
                onSuccess()
            }
        } catch (error: any) {
            console.error('Error setting up Slack:', error)
            toast.error(error.message || 'Failed to set up Slack')
        } finally {
            isSubmitting = false
        }
    }

    function handleCancel() {
        botToken = ''
        appToken = ''
        if (onCancel) {
            onCancel()
        }
    }
</script>

<ConnectorSheet
    {open}
    title="Add Slack"
    logo={slackLogo}
    submitLabel="Add source"
    submitting={isSubmitting}
    onSubmit={handleSubmit}
    onCancel={handleCancel}>
    <Section title="1. Create a Slack app">
        <p class="text-muted-foreground text-sm">
            Create an app at <a
                href="https://api.slack.com/apps"
                target="_blank"
                rel="noreferrer"
                class="text-link hover:underline">api.slack.com/apps</a
            >, install it to your workspace and copy its bot token.
        </p>
    </Section>
    <Section title="2. Paste credentials">
        <div class="space-y-4">
            <Field label="Bot token" id="bot-token">
                {#snippet children({ describedBy })}
                    <Input
                        id="bot-token"
                        bind:value={botToken}
                        placeholder="xoxb-..."
                        type="password"
                        autocomplete="off"
                        aria-describedby={describedBy}
                        required />
                {/snippet}
            </Field>
            <Field
                label="App-level token"
                id="app-token"
                optional
                help="Turns on realtime updates through Socket Mode. Create it under Basic Information, with the connections:write scope.">
                {#snippet children({ describedBy })}
                    <Input
                        id="app-token"
                        bind:value={appToken}
                        placeholder="xapp-..."
                        type="password"
                        autocomplete="off"
                        aria-describedby={describedBy} />
                {/snippet}
            </Field>
        </div>
    </Section>
</ConnectorSheet>
