<script lang="ts">
    import MaskedCredentialInput from '$lib/components/masked-credential-input.svelte'
    import { enhance } from '$app/forms'
    import {
        Field,
        InlineAlert,
        SaveBar,
        Section,
        SettingRows,
        UnsavedChangesGuard,
    } from '$lib/components/app'
    import SourcePauseRow from '$lib/components/sources/source-pause-row.svelte'
    import { Input } from '$lib/components/ui/input'
    import type { PageProps } from './$types'

    let { data }: PageProps = $props()

    let enabled = $state(data.source.isActive)
    let botToken = $state('')
    let appToken = $state('')

    let isSubmitting = $state(false)
    let formErrors = $state<string[]>([])
    let hasUnsavedChanges = $state(false)
    let skipUnsavedCheck = $state(false)

    let originalEnabled = data.source.isActive

    $effect(() => {
        hasUnsavedChanges =
            enabled !== originalEnabled || botToken.trim() !== '' || appToken.trim() !== ''
    })

    function validateForm(): boolean {
        formErrors = []

        const trimmedBotToken = botToken.trim()
        const trimmedAppToken = appToken.trim()

        if (trimmedBotToken && !trimmedBotToken.startsWith('xoxb-')) {
            formErrors = [...formErrors, 'Bot token must start with xoxb-']
        }

        if (trimmedAppToken && !trimmedAppToken.startsWith('xapp-')) {
            formErrors = [...formErrors, 'App-Level Token must start with xapp-']
        }

        return formErrors.length === 0
    }
</script>

<UnsavedChangesGuard dirty={hasUnsavedChanges} bypass={skipUnsavedCheck} />

<svelte:head>
    <title>{data.source.name} - Sources - Omni</title>
</svelte:head>

<form
    method="POST"
    class="space-y-10"
    use:enhance={({ cancel }) => {
        if (!validateForm()) {
            cancel()
            return
        }

        isSubmitting = true
        return async ({ result, update }) => {
            if (result.type === 'redirect') {
                skipUnsavedCheck = true
                hasUnsavedChanges = false
            }

            await update()
            isSubmitting = false
        }
    }}>
    {#if formErrors.length > 0}
        <InlineAlert
            tone="danger"
            title="Couldn't save the configuration"
            description={formErrors.join(' ')} />
    {/if}

    <Section title="Sync">
        <SettingRows>
            <SourcePauseRow bind:enabled />
        </SettingRows>
        <p class="text-muted-foreground mt-3 text-sm">
            Omni indexes every public channel the bot has been added to.
        </p>
    </Section>

    <Section title="Credentials">
        <div class="space-y-4">
            <Field
                label="Bot token"
                id="bot-token"
                help="Create a Slack app and copy its bot token from api.slack.com/apps.">
                {#snippet children({ describedBy })}
                    <MaskedCredentialInput
                        id="bot-token"
                        name="botToken"
                        bind:value={botToken}
                        hasStoredValue={data.storedCredentials.botToken}
                        placeholder="xoxb-..."
                        aria-describedby={describedBy} />
                {/snippet}
            </Field>
            <Field
                label="App-level token"
                id="app-token"
                optional
                help="Turns on realtime updates through Socket Mode. Create it under Basic Information, with the connections:write scope.">
                {#snippet children({ describedBy })}
                    <MaskedCredentialInput
                        id="app-token"
                        name="appToken"
                        bind:value={appToken}
                        hasStoredValue={data.storedCredentials.appToken}
                        placeholder="xapp-..."
                        aria-describedby={describedBy} />
                {/snippet}
            </Field>
        </div>
    </Section>

    <SaveBar
        dirty={hasUnsavedChanges}
        saving={isSubmitting}
        onDiscard={() => {
            enabled = originalEnabled
            botToken = ''
            appToken = ''
            formErrors = []
        }} />
</form>
