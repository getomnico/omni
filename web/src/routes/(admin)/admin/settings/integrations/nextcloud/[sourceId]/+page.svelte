<script lang="ts">
    import { enhance } from '$app/forms'
    import { Field, InlineAlert, SaveBar, Section, SettingRows } from '$lib/components/app'
    import SourcePauseRow from '$lib/components/sources/source-pause-row.svelte'
    import { Input } from '$lib/components/ui/input'
    import { onMount } from 'svelte'
    import { beforeNavigate } from '$app/navigation'
    import type { PageProps } from './$types'
    import type { NextcloudSourceConfig } from '$lib/types'

    let { data }: PageProps = $props()

    const cfg = (data.source.config as Partial<NextcloudSourceConfig>) ?? {}

    // ── Connection settings ────────────────────────────────────────────────
    let enabled = $state(data.source.isActive)
    let serverUrl = $state(cfg.server_url ?? '')
    let basePath = $state(cfg.base_path ?? '/')

    // ── Credentials ────────────────────────────────────────────────────────
    let username = $state(data.principalEmail ?? '')
    let password = $state('')

    // ── File filters ───────────────────────────────────────────────────────
    let extensionAllowlist = $state(
        Array.isArray(cfg.extension_allowlist) ? cfg.extension_allowlist.join(', ') : '',
    )
    let extensionDenylist = $state(
        Array.isArray(cfg.extension_denylist) ? cfg.extension_denylist.join(', ') : '',
    )

    // ── File size ──────────────────────────────────────────────────────────
    let maxFileSizeMb = $state(
        cfg.max_file_size && cfg.max_file_size > 0
            ? Math.round(cfg.max_file_size / (1024 * 1024))
            : 0,
    )

    // ── UI state ───────────────────────────────────────────────────────────
    let isSubmitting = $state(false)
    let formErrors = $state<string[]>([])
    let hasUnsavedChanges = $state(false)
    let skipUnsavedCheck = $state(false)

    let beforeUnloadHandler: ((e: BeforeUnloadEvent) => void) | null = null

    // Originals for dirty-tracking
    const origEnabled = data.source.isActive
    const origServerUrl = cfg.server_url ?? ''
    const origBasePath = cfg.base_path ?? '/'
    const origUsername = data.principalEmail ?? ''
    const origAllowlist = Array.isArray(cfg.extension_allowlist)
        ? cfg.extension_allowlist.join(', ')
        : ''
    const origDenylist = Array.isArray(cfg.extension_denylist)
        ? cfg.extension_denylist.join(', ')
        : ''
    const origMaxSizeMb =
        cfg.max_file_size && cfg.max_file_size > 0
            ? Math.round(cfg.max_file_size / (1024 * 1024))
            : 0

    $effect(() => {
        hasUnsavedChanges =
            enabled !== origEnabled ||
            serverUrl !== origServerUrl ||
            basePath !== origBasePath ||
            username !== origUsername ||
            password !== '' ||
            extensionAllowlist !== origAllowlist ||
            extensionDenylist !== origDenylist ||
            maxFileSizeMb !== origMaxSizeMb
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
        if (!serverUrl.trim()) {
            formErrors = [...formErrors, 'Nextcloud server URL is required']
        }
        if (!username.trim()) {
            formErrors = [...formErrors, 'Username is required']
        }
        return formErrors.length === 0
    }
</script>

<svelte:head>
    <title>Configure Nextcloud - {data.source.name}</title>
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
        <div class="space-y-4">
            <Field
                label="Nextcloud server URL"
                id="serverUrl"
                help="The base URL of your Nextcloud instance, without /remote.php.">
                {#snippet children({ describedBy, invalid })}
                    <Input
                        id="serverUrl"
                        name="serverUrl"
                        bind:value={serverUrl}
                        placeholder="https://cloud.example.com"
                        required
                        aria-describedby={describedBy}
                        aria-invalid={invalid} />
                {/snippet}
            </Field>
            <Field
                label="Base path"
                id="basePath"
                help="Only sync files under this path, for example /Documents. Leave as / for everything.">
                {#snippet children({ describedBy, invalid })}
                    <Input
                        id="basePath"
                        name="basePath"
                        bind:value={basePath}
                        placeholder="/ (entire file tree)"
                        aria-describedby={describedBy}
                        aria-invalid={invalid} />
                {/snippet}
            </Field>
        </div>
    </Section>

    <Section
        title="Credentials"
        description="Leave the password blank to keep its saved value. Fill it in to replace it.">
        <div class="space-y-4">
            <Field label="Username" id="username">
                {#snippet children({ describedBy, invalid })}
                    <Input
                        id="username"
                        name="username"
                        bind:value={username}
                        placeholder="your-username"
                        autocomplete="username"
                        required
                        aria-describedby={describedBy}
                        aria-invalid={invalid} />
                {/snippet}
            </Field>
            <Field
                label="Password"
                id="password"
                help="If two-factor authentication is enabled, create an app password in your Nextcloud security settings.">
                {#snippet children({ describedBy, invalid })}
                    <Input
                        id="password"
                        name="password"
                        bind:value={password}
                        type="password"
                        placeholder="Enter a new password to update"
                        autocomplete="new-password"
                        aria-describedby={describedBy}
                        aria-invalid={invalid} />
                {/snippet}
            </Field>
        </div>
    </Section>

    <Section title="Filters">
        <div class="space-y-4">
            <Field
                label="Only sync these file extensions"
                id="extensionAllowlist"
                help="Comma-separated.">
                {#snippet children({ describedBy, invalid })}
                    <Input
                        id="extensionAllowlist"
                        name="extensionAllowlist"
                        bind:value={extensionAllowlist}
                        placeholder="pdf, docx, md (leave blank for all)"
                        aria-describedby={describedBy}
                        aria-invalid={invalid} />
                {/snippet}
            </Field>
            <Field
                label="Never sync these file extensions"
                id="extensionDenylist"
                help="Comma-separated. The denylist takes priority over the allowlist.">
                {#snippet children({ describedBy, invalid })}
                    <Input
                        id="extensionDenylist"
                        name="extensionDenylist"
                        bind:value={extensionDenylist}
                        placeholder="tmp, log, bak"
                        aria-describedby={describedBy}
                        aria-invalid={invalid} />
                {/snippet}
            </Field>
            <Field
                label="Skip files larger than (MB)"
                id="maxFileSizeMb"
                help="Set to 0 for no limit. Useful to skip very large binary files.">
                {#snippet children({ describedBy, invalid })}
                    <Input
                        id="maxFileSizeMb"
                        name="maxFileSizeMb"
                        bind:value={maxFileSizeMb}
                        type="number"
                        min={0}
                        class="w-40"
                        aria-describedby={describedBy}
                        aria-invalid={invalid} />
                {/snippet}
            </Field>
        </div>
    </Section>

    <SaveBar
        dirty={hasUnsavedChanges}
        saving={isSubmitting}
        onDiscard={() => {
            enabled = origEnabled
            serverUrl = origServerUrl
            basePath = origBasePath
            username = origUsername
            password = ''
            extensionAllowlist = origAllowlist
            extensionDenylist = origDenylist
            maxFileSizeMb = origMaxSizeMb
            formErrors = []
        }} />
</form>
