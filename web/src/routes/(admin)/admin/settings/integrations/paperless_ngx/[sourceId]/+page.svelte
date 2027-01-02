<script lang="ts">
    import MaskedCredentialInput from '$lib/components/masked-credential-input.svelte'
    import { enhance } from '$app/forms'
    import {
        Field,
        InlineAlert,
        SaveBar,
        Section,
        SettingRows,
        SetupGuideLink,
        UnsavedChangesGuard,
    } from '$lib/components/app'
    import SourcePauseRow from '$lib/components/sources/source-pause-row.svelte'
    import { Input } from '$lib/components/ui/input'
    import type { PageProps } from './$types'
    import type { PaperlessNgxSourceConfig } from '$lib/types'

    let { data }: PageProps = $props()

    const cfg = (data.source.config as Partial<PaperlessNgxSourceConfig>) ?? {}

    let enabled = $state(data.source.isActive)
    let baseUrl = $state(cfg.base_url ?? '')
    let apiKey = $state('')

    let isSubmitting = $state(false)
    let formErrors = $state<string[]>([])
    let hasUnsavedChanges = $state(false)
    let skipUnsavedCheck = $state(false)

    const origEnabled = data.source.isActive
    const origBaseUrl = cfg.base_url ?? ''

    $effect(() => {
        hasUnsavedChanges = enabled !== origEnabled || baseUrl !== origBaseUrl || apiKey !== ''
    })

    function validateForm(): boolean {
        formErrors = []
        if (!baseUrl.trim()) {
            formErrors = [...formErrors, 'Paperless-ngx URL is required']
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
    use:enhance={() => {
        if (!validateForm()) return async () => {}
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
    </Section>

    <Section title="Connection">
        <Field label="Paperless-ngx URL" id="base_url">
            {#snippet children({ describedBy, invalid })}
                <Input
                    id="base_url"
                    name="base_url"
                    bind:value={baseUrl}
                    placeholder="https://paperless.example.com"
                    required
                    aria-describedby={describedBy}
                    aria-invalid={invalid} />
            {/snippet}
        </Field>
    </Section>

    <Section title="Credentials">
        {#snippet action()}
            <SetupGuideLink page="paperless" />
        {/snippet}
        <Field
            label="API key"
            id="api_key"
            help="Its user must be able to view users, documents, tags, correspondents, document types, storage paths and custom fields.">
            {#snippet children({ describedBy, invalid })}
                <MaskedCredentialInput
                    id="api_key"
                    name="api_key"
                    bind:value={apiKey}
                    hasStoredValue={data.storedCredentials.apiKey}
                    aria-describedby={describedBy}
                    aria-invalid={invalid} />
            {/snippet}
        </Field>
    </Section>

    <SaveBar
        dirty={hasUnsavedChanges}
        saving={isSubmitting}
        onDiscard={() => {
            enabled = origEnabled
            baseUrl = origBaseUrl
            apiKey = ''
            formErrors = []
        }} />
</form>
