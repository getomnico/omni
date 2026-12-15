<script lang="ts">
    import { enhance } from '$app/forms'
    import { Button } from '$lib/components/ui/button'
    import { Input } from '$lib/components/ui/input'
    import { Chip, Field, InlineAlert, SaveBar, Section, SettingRows } from '$lib/components/app'
    import SourcePauseRow from '$lib/components/sources/source-pause-row.svelte'
    import { onMount } from 'svelte'
    import { beforeNavigate } from '$app/navigation'
    import type { PageProps } from './$types'
    import type { ImapSourceConfig } from '$lib/types'

    let { data }: PageProps = $props()

    const cfg = (data.source.config as Partial<ImapSourceConfig>) ?? {}

    // ── Connection settings ────────────────────────────────────────────────
    let enabled = $state(data.source.isActive)
    let host = $state(cfg.host ?? '')
    let port = $state(cfg.port ?? 993)

    // ── Credentials ────────────────────────────────────────────────────────
    // principalEmail is the stored username (not sensitive).
    // password is always blank; the user only fills it in to change it.
    let username = $state(data.principalEmail ?? '')
    let password = $state('')

    // ── Folder filters ─────────────────────────────────────────────────────
    let folderAllowlist = $state<string[]>(
        Array.isArray(cfg.folder_allowlist) ? [...cfg.folder_allowlist] : [],
    )
    let folderDenylist = $state<string[]>(
        Array.isArray(cfg.folder_denylist) ? [...cfg.folder_denylist] : [],
    )
    let allowlistInput = $state('')
    let denylistInput = $state('')

    // ── Message size ───────────────────────────────────────────────────────
    let maxMessageSizeMb = $state(
        cfg.max_message_size && cfg.max_message_size > 0
            ? Math.round(cfg.max_message_size / (1024 * 1024))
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
    const origHost = cfg.host ?? ''
    const origPort = cfg.port ?? 993
    const origUsername = data.principalEmail ?? ''
    const origAllowlist = Array.isArray(cfg.folder_allowlist) ? [...cfg.folder_allowlist] : []
    const origDenylist = Array.isArray(cfg.folder_denylist) ? [...cfg.folder_denylist] : []
    const origMaxSizeMb =
        cfg.max_message_size && cfg.max_message_size > 0
            ? Math.round(cfg.max_message_size / (1024 * 1024))
            : 0

    $effect(() => {
        hasUnsavedChanges =
            enabled !== origEnabled ||
            host !== origHost ||
            port !== origPort ||
            username !== origUsername ||
            password !== '' ||
            JSON.stringify([...folderAllowlist].sort()) !==
                JSON.stringify([...origAllowlist].sort()) ||
            JSON.stringify([...folderDenylist].sort()) !==
                JSON.stringify([...origDenylist].sort()) ||
            maxMessageSizeMb !== origMaxSizeMb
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
        if (!host.trim()) {
            formErrors = [...formErrors, 'IMAP server host is required']
        }
        if (port < 1 || port > 65535) {
            formErrors = [...formErrors, 'Port must be between 1 and 65535']
        }
        if (!username.trim()) {
            formErrors = [...formErrors, 'Username is required']
        }
        return formErrors.length === 0
    }

    // ── Folder-tag helpers ─────────────────────────────────────────────────
    function addAllowlistFolder() {
        const f = allowlistInput.trim()
        if (f && !folderAllowlist.includes(f)) {
            folderAllowlist = [...folderAllowlist, f]
            allowlistInput = ''
        }
    }

    function removeAllowlistFolder(f: string) {
        folderAllowlist = folderAllowlist.filter((x) => x !== f)
    }

    function addDenylistFolder() {
        const f = denylistInput.trim()
        if (f && !folderDenylist.includes(f)) {
            folderDenylist = [...folderDenylist, f]
            denylistInput = ''
        }
    }

    function removeDenylistFolder(f: string) {
        folderDenylist = folderDenylist.filter((x) => x !== f)
    }
</script>

<svelte:head>
    <title>Configure IMAP - {data.source.name}</title>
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

    <Section title="Connection" description="Omni connects over TLS, usually on port 993.">
        <div class="grid grid-cols-3 gap-3">
            <Field label="IMAP server" id="host" class="col-span-2">
                {#snippet children({ describedBy })}
                    <Input
                        id="host"
                        name="host"
                        bind:value={host}
                        placeholder="imap.example.com"
                        aria-describedby={describedBy}
                        required />
                {/snippet}
            </Field>
            <Field label="Port" id="port">
                {#snippet children({ describedBy })}
                    <Input
                        id="port"
                        name="port"
                        type="number"
                        bind:value={port}
                        min={1}
                        max={65535}
                        aria-describedby={describedBy} />
                {/snippet}
            </Field>
        </div>
    </Section>

    <Section
        title="Credentials"
        description="Leave the password blank to keep the saved one. Fill it in to replace it.">
        <div class="space-y-4">
            <Field label="Username or email" id="username">
                {#snippet children({ describedBy })}
                    <Input
                        id="username"
                        name="username"
                        bind:value={username}
                        placeholder="you@example.com"
                        autocomplete="username"
                        aria-describedby={describedBy}
                        required />
                {/snippet}
            </Field>
            <Field
                label="Password"
                id="password"
                help="Use an app-specific password if two-factor authentication is enabled on your account.">
                {#snippet children({ describedBy })}
                    <Input
                        id="password"
                        name="password"
                        type="password"
                        bind:value={password}
                        placeholder="Enter a new password to update"
                        autocomplete="new-password"
                        aria-describedby={describedBy} />
                {/snippet}
            </Field>
        </div>
    </Section>

    <Section title="Folders">
        <div class="space-y-6">
            <Field
                label="Only sync these folders"
                id="folder-allowlist"
                help="Leave empty to sync all folders. If set, only listed folders are indexed.">
                {#snippet children({ describedBy })}
                    <div class="flex gap-2">
                        <Input
                            id="folder-allowlist"
                            bind:value={allowlistInput}
                            placeholder="e.g. INBOX"
                            class="flex-1"
                            aria-describedby={describedBy}
                            onkeydown={(e) => {
                                if (e.key === 'Enter') {
                                    e.preventDefault()
                                    addAllowlistFolder()
                                }
                            }} />
                        <Button
                            type="button"
                            variant="outline"
                            onclick={addAllowlistFolder}
                            disabled={!allowlistInput.trim()}>
                            Add
                        </Button>
                    </div>
                {/snippet}
            </Field>
            {#if folderAllowlist.length > 0}
                <div class="flex flex-wrap gap-2">
                    {#each folderAllowlist as folder}
                        <input type="hidden" name="folderAllowlist" value={folder} />
                        <Chip
                            onRemove={() => removeAllowlistFolder(folder)}
                            removeLabel="Remove {folder}">
                            {folder}
                        </Chip>
                    {/each}
                </div>
            {/if}

            <Field
                label="Never sync these folders"
                id="folder-denylist"
                help="The denylist takes priority over the allowlist.">
                {#snippet children({ describedBy })}
                    <div class="flex gap-2">
                        <Input
                            id="folder-denylist"
                            bind:value={denylistInput}
                            placeholder="e.g. Spam, Trash"
                            class="flex-1"
                            aria-describedby={describedBy}
                            onkeydown={(e) => {
                                if (e.key === 'Enter') {
                                    e.preventDefault()
                                    addDenylistFolder()
                                }
                            }} />
                        <Button
                            type="button"
                            variant="outline"
                            onclick={addDenylistFolder}
                            disabled={!denylistInput.trim()}>
                            Add
                        </Button>
                    </div>
                {/snippet}
            </Field>
            {#if folderDenylist.length > 0}
                <div class="flex flex-wrap gap-2">
                    {#each folderDenylist as folder}
                        <input type="hidden" name="folderDenylist" value={folder} />
                        <Chip
                            onRemove={() => removeDenylistFolder(folder)}
                            removeLabel="Remove {folder}">
                            {folder}
                        </Chip>
                    {/each}
                </div>
            {/if}
        </div>
    </Section>

    <Section title="Limits">
        <Field
            label="Skip messages larger than (MB)"
            id="maxMessageSizeMb"
            help="Set to 0 for no limit. Useful to skip large attachments.">
            {#snippet children({ describedBy })}
                <Input
                    id="maxMessageSizeMb"
                    name="maxMessageSizeMb"
                    type="number"
                    bind:value={maxMessageSizeMb}
                    min={0}
                    class="w-40"
                    aria-describedby={describedBy} />
            {/snippet}
        </Field>
    </Section>

    <SaveBar
        dirty={hasUnsavedChanges}
        saving={isSubmitting}
        onDiscard={() => {
            enabled = origEnabled
            host = origHost
            port = origPort
            username = origUsername
            password = ''
            folderAllowlist = [...origAllowlist]
            folderDenylist = [...origDenylist]
            maxMessageSizeMb = origMaxSizeMb
            formErrors = []
        }} />
</form>
