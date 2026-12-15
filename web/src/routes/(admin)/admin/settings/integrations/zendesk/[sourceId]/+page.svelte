<script lang="ts">
    import { enhance } from '$app/forms'
    import {
        Field,
        InlineAlert,
        SaveBar,
        Section,
        SettingRow,
        SettingRows,
    } from '$lib/components/app'
    import SourcePauseRow from '$lib/components/sources/source-pause-row.svelte'
    import { Input } from '$lib/components/ui/input'
    import { Switch } from '$lib/components/ui/switch'
    import * as Select from '$lib/components/ui/select'
    import { onMount } from 'svelte'
    import { beforeNavigate } from '$app/navigation'
    import type { PageProps } from './$types'
    import { AuthType, type ZendeskSourceConfig } from '$lib/types'

    let { data }: PageProps = $props()

    const cfg = data.source.config as ZendeskSourceConfig

    let enabled = $state(data.source.isActive)
    let syncTickets = $state(cfg.sync_tickets ?? true)
    let syncHelpCenter = $state(cfg.sync_help_center ?? true)

    type CredentialType = 'api_token' | 'access_token'

    const origCredentialType: CredentialType =
        data.authType === AuthType.BEARER_TOKEN ? 'access_token' : 'api_token'

    let credentialType = $state<CredentialType>(origCredentialType)
    let email = $state(data.principalEmail ?? '')
    let apiToken = $state('')
    let accessToken = $state('')

    let isSubmitting = $state(false)
    let formErrors = $state<string[]>([])
    let skipUnsavedCheck = $state(false)

    let beforeUnloadHandler: ((e: BeforeUnloadEvent) => void) | null = null

    const origEnabled = data.source.isActive
    const origSyncTickets = cfg.sync_tickets ?? true
    const origSyncHelpCenter = cfg.sync_help_center ?? true
    const origEmail = data.principalEmail ?? ''

    const hasUnsavedChanges = $derived(
        enabled !== origEnabled ||
            syncTickets !== origSyncTickets ||
            syncHelpCenter !== origSyncHelpCenter ||
            credentialType !== origCredentialType ||
            email !== origEmail ||
            apiToken !== '' ||
            accessToken !== '',
    )

    onMount(() => {
        beforeUnloadHandler = (e: BeforeUnloadEvent) => {
            if (hasUnsavedChanges && !skipUnsavedCheck) {
                e.preventDefault()
                e.returnValue = ''
            }
        }
        window.addEventListener('beforeunload', beforeUnloadHandler)
        return () => {
            if (beforeUnloadHandler) {
                window.removeEventListener('beforeunload', beforeUnloadHandler)
            }
        }
    })

    beforeNavigate(({ cancel }) => {
        if (hasUnsavedChanges && !skipUnsavedCheck) {
            const shouldLeave = confirm(
                'You have unsaved changes. Are you sure you want to leave this page?',
            )
            if (!shouldLeave) cancel()
        }
    })

    function validateForm(): boolean {
        formErrors = []
        if (!syncTickets && !syncHelpCenter) {
            formErrors = [...formErrors, 'Select at least one thing to sync']
        }
        if (credentialType === 'api_token') {
            if (apiToken && !email.trim()) {
                formErrors = [...formErrors, 'Admin email is required when updating the API token']
            }
            if (!apiToken && email.trim() !== origEmail) {
                formErrors = [...formErrors, 'Enter the API token to change the admin email']
            }
        } else if (!accessToken && origCredentialType !== 'access_token') {
            formErrors = [...formErrors, 'Access token is required']
        }
        return formErrors.length === 0
    }
</script>

<svelte:head>
    <title>Configure Zendesk - {data.source.name}</title>
</svelte:head>

<form
    method="POST"
    class="space-y-10"
    use:enhance={() => {
        if (!validateForm()) return async () => {}
        isSubmitting = true
        return async ({ result, update }) => {
            if (result.type === 'redirect') {
                skipUnsavedCheck = true
                if (beforeUnloadHandler) {
                    window.removeEventListener('beforeunload', beforeUnloadHandler)
                    beforeUnloadHandler = null
                }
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
            <SettingRow
                label="Sync tickets"
                description="Index Zendesk Support tickets."
                for="syncTickets">
                <Switch id="syncTickets" name="syncTickets" bind:checked={syncTickets} />
            </SettingRow>
            <SettingRow
                label="Sync Help Center articles"
                description="Index Help Center articles."
                for="syncHelpCenter">
                <Switch id="syncHelpCenter" name="syncHelpCenter" bind:checked={syncHelpCenter} />
            </SettingRow>
        </SettingRows>
    </Section>

    <Section title="Connection">
        <Field
            label="Zendesk subdomain"
            id="subdomain"
            help="https://{cfg.subdomain}.zendesk.com. To use a different Zendesk account, create a new source.">
            {#snippet children({ describedBy })}
                <Input
                    id="subdomain"
                    value={cfg.subdomain}
                    readonly
                    disabled
                    aria-describedby={describedBy} />
            {/snippet}
        </Field>
    </Section>

    <Section
        title="Credentials"
        description="Leave a secret blank to keep its saved value. Fill it in to replace it.">
        <div class="space-y-4">
            <Field label="Credential type" id="credentialType">
                {#snippet children()}
                    <Select.Root type="single" bind:value={credentialType}>
                        <Select.Trigger id="credentialType" class="w-full">
                            {credentialType === 'api_token'
                                ? 'API token'
                                : 'OAuth access token (advanced)'}
                        </Select.Trigger>
                        <Select.Content>
                            <Select.Item value="api_token">API token</Select.Item>
                            <Select.Item value="access_token"
                                >OAuth access token (advanced)</Select.Item>
                        </Select.Content>
                    </Select.Root>
                    <input type="hidden" name="credentialType" value={credentialType} />
                {/snippet}
            </Field>

            {#if credentialType === 'api_token'}
                <Field label="Admin email" id="email">
                    {#snippet children({ describedBy, invalid })}
                        <Input
                            id="email"
                            name="email"
                            type="email"
                            bind:value={email}
                            placeholder="admin@example.com"
                            autocomplete="username"
                            aria-describedby={describedBy}
                            aria-invalid={invalid} />
                    {/snippet}
                </Field>

                <Field
                    label="API token"
                    id="apiToken"
                    help="Created in Admin Center under Apps and integrations, then APIs, then Zendesk API, by an admin user.">
                    {#snippet children({ describedBy, invalid })}
                        <Input
                            id="apiToken"
                            name="apiToken"
                            type="password"
                            bind:value={apiToken}
                            placeholder="Enter a new token to update"
                            autocomplete="new-password"
                            aria-describedby={describedBy}
                            aria-invalid={invalid} />
                    {/snippet}
                </Field>
            {:else}
                <Field
                    label="Access token"
                    id="accessToken"
                    help="An OAuth access token for this account with read access, belonging to an admin. Omni can't refresh it: when it expires, syncs fail until you save a new token.">
                    {#snippet children({ describedBy, invalid })}
                        <Input
                            id="accessToken"
                            name="accessToken"
                            type="password"
                            bind:value={accessToken}
                            autocomplete="new-password"
                            aria-describedby={describedBy}
                            aria-invalid={invalid} />
                    {/snippet}
                </Field>
            {/if}
        </div>
    </Section>

    <SaveBar
        dirty={hasUnsavedChanges}
        saving={isSubmitting}
        onDiscard={() => {
            enabled = origEnabled
            syncTickets = origSyncTickets
            syncHelpCenter = origSyncHelpCenter
            credentialType = origCredentialType
            email = origEmail
            apiToken = ''
            accessToken = ''
            formErrors = []
        }} />
</form>
