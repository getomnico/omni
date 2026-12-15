<script lang="ts">
    import { enhance } from '$app/forms'
    import { Field, InlineAlert, SaveBar, Section, SettingRows } from '$lib/components/app'
    import SourcePauseRow from '$lib/components/sources/source-pause-row.svelte'
    import { Input } from '$lib/components/ui/input'
    import { onMount } from 'svelte'
    import { beforeNavigate } from '$app/navigation'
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

    let beforeUnloadHandler: ((e: BeforeUnloadEvent) => void) | null = null

    const origEnabled = data.source.isActive
    const origBaseUrl = cfg.base_url ?? ''

    $effect(() => {
        hasUnsavedChanges = enabled !== origEnabled || baseUrl !== origBaseUrl || apiKey !== ''
    })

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
        if (!baseUrl.trim()) {
            formErrors = [...formErrors, 'Paperless-ngx URL is required']
        }
        return formErrors.length === 0
    }
</script>

<svelte:head>
    <title>Configure Paperless-ngx - {data.source.name}</title>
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
        </SettingRows>
    </Section>

    <Section title="Connection">
        <Field
            label="Paperless-ngx URL"
            id="base_url"
            help="The base URL of your paperless-ngx instance.">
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

    <Section
        title="Credentials"
        description="Leave the field blank to keep its saved value. Fill it in to replace it.">
        <Field
            label="API key"
            id="api_key"
            help="Generate an API token in paperless-ngx under Settings → API.">
            {#snippet children({ describedBy, invalid })}
                <Input
                    id="api_key"
                    name="api_key"
                    type="password"
                    bind:value={apiKey}
                    placeholder="Enter a new API key to update"
                    autocomplete="new-password"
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
