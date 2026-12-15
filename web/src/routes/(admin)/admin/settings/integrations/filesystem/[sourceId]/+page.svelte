<script lang="ts">
    import { enhance } from '$app/forms'
    import { InlineAlert, SaveBar, Section, SettingRow, SettingRows } from '$lib/components/app'
    import { Switch } from '$lib/components/ui/switch'
    import { onMount } from 'svelte'
    import { beforeNavigate } from '$app/navigation'
    import type { PageProps } from './$types'
    import type { FilesystemSourceConfig } from '$lib/types'
    import FilesystemConnectorForm from '$lib/components/filesystem-connector-form.svelte'

    let { data }: PageProps = $props()

    const getConfig = (): Partial<FilesystemSourceConfig> => {
        if (!data.source?.config) return {}
        return typeof data.source.config === 'string'
            ? JSON.parse(data.source.config)
            : data.source.config
    }

    const config = getConfig()

    let filesystemEnabled = $state(data.source ? data.source.isActive : false)
    let name = $state(data.source?.name || '')
    let basePath = $state(config.base_path || '')
    let fileExtensions = $state<string[]>(
        config.file_extensions && Array.isArray(config.file_extensions)
            ? config.file_extensions
            : [],
    )
    let excludePatterns = $state<string[]>(
        config.exclude_patterns && Array.isArray(config.exclude_patterns)
            ? config.exclude_patterns
            : [],
    )
    let maxFileSizeMb = $state(
        config.max_file_size_bytes ? Math.round(config.max_file_size_bytes / (1024 * 1024)) : 10,
    )
    let isSubmitting = $state(false)
    let formErrors = $state<string[]>([])
    let hasUnsavedChanges = $state(false)
    let skipUnsavedCheck = $state(false)

    let beforeUnloadHandler: ((e: BeforeUnloadEvent) => void) | null = null

    let originalFilesystemEnabled = data.source ? data.source.isActive : false
    let originalBasePath = basePath
    let originalFileExtensions: string[] = [...fileExtensions]
    let originalExcludePatterns: string[] = [...excludePatterns]
    let originalMaxFileSizeMb = maxFileSizeMb

    function validateForm() {
        formErrors = []

        if (filesystemEnabled && !basePath.trim()) {
            formErrors = [
                ...formErrors,
                'Base path is required when filesystem indexing is enabled',
            ]
            return false
        }

        if (filesystemEnabled && !basePath.startsWith('/')) {
            formErrors = [...formErrors, 'Base path must be an absolute path (starting with /)']
            return false
        }

        if (maxFileSizeMb < 1) {
            formErrors = [...formErrors, 'Max file size must be at least 1 MB']
            return false
        }

        return true
    }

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
            if (!shouldLeave) {
                cancel()
            }
        }
    })

    $effect(() => {
        const extensionsChanged =
            JSON.stringify(fileExtensions.sort()) !== JSON.stringify(originalFileExtensions.sort())

        const patternsChanged =
            JSON.stringify(excludePatterns.sort()) !==
            JSON.stringify(originalExcludePatterns.sort())

        hasUnsavedChanges =
            filesystemEnabled !== originalFilesystemEnabled ||
            basePath !== originalBasePath ||
            maxFileSizeMb !== originalMaxFileSizeMb ||
            extensionsChanged ||
            patternsChanged
    })
</script>

<svelte:head>
    <title>Configure Filesystem - {data.source.name}</title>
</svelte:head>

<form
    method="POST"
    class="space-y-10"
    use:enhance={() => {
        if (!validateForm()) {
            return async () => {}
        }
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
            <SettingRow
                label="Pause syncing"
                description="Keeps indexed data but stops checking for changes.">
                <Switch
                    checked={!filesystemEnabled}
                    onCheckedChange={(paused) => (filesystemEnabled = !paused)}
                    aria-label="Pause syncing" />
                {#if filesystemEnabled}
                    <input type="hidden" name="filesystemEnabled" value="on" />
                {/if}
            </SettingRow>
        </SettingRows>
    </Section>

    <Section title="Directory">
        <FilesystemConnectorForm
            bind:name
            bind:basePath
            bind:fileExtensions
            bind:excludePatterns
            bind:maxFileSizeMb
            disabled={!filesystemEnabled} />
    </Section>

    <SaveBar
        dirty={hasUnsavedChanges}
        saving={isSubmitting}
        onDiscard={() => {
            filesystemEnabled = originalFilesystemEnabled
            basePath = originalBasePath
            fileExtensions = [...originalFileExtensions]
            excludePatterns = [...originalExcludePatterns]
            maxFileSizeMb = originalMaxFileSizeMb
            formErrors = []
        }} />
</form>
