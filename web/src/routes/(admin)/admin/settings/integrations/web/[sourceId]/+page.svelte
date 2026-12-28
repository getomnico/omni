<script lang="ts">
    import { enhance } from '$app/forms'
    import {
        InlineAlert,
        SaveBar,
        Section,
        SettingRows,
        UnsavedChangesGuard,
    } from '$lib/components/app'
    import SourcePauseRow from '$lib/components/sources/source-pause-row.svelte'
    import type { PageProps } from './$types'
    import type { WebSourceConfig } from '$lib/types'
    import WebConnectorForm from '$lib/components/web-connector-form.svelte'

    let { data }: PageProps = $props()

    const getConfig = (): Partial<WebSourceConfig> => {
        if (!data.source?.config) return {}
        return typeof data.source.config === 'string'
            ? JSON.parse(data.source.config)
            : data.source.config
    }

    const config = getConfig()

    let enabled = $state(data.source.isActive)
    let rootUrl = $state(config.root_url || '')
    let maxDepth = $state(config.max_depth ?? 10)
    let maxPages = $state(config.max_pages ?? 10000)
    let respectRobotsTxt = $state(config.respect_robots_txt ?? true)
    let includeSubdomains = $state(config.include_subdomains ?? false)
    let privateNetwork = $state(config.private_network ?? false)
    let blacklistPatterns = $state<string[]>(
        config.blacklist_patterns && Array.isArray(config.blacklist_patterns)
            ? config.blacklist_patterns
            : [],
    )
    let userAgent = $state(config.user_agent || '')
    let isSubmitting = $state(false)
    let formErrors = $state<string[]>([])
    let hasUnsavedChanges = $state(false)
    let skipUnsavedCheck = $state(false)

    let originalEnabled = data.source.isActive
    let originalRootUrl = rootUrl
    let originalMaxDepth = maxDepth
    let originalMaxPages = maxPages
    let originalRespectRobotsTxt = respectRobotsTxt
    let originalIncludeSubdomains = includeSubdomains
    let originalPrivateNetwork = privateNetwork
    let originalBlacklistPatterns: string[] = [...blacklistPatterns]
    let originalUserAgent = userAgent

    function validateForm() {
        formErrors = []

        if (enabled && !rootUrl.trim()) {
            formErrors = [...formErrors, 'Root URL is required when web crawler is enabled']
            return false
        }

        if (enabled && rootUrl.trim()) {
            try {
                new URL(rootUrl.trim())
            } catch {
                formErrors = [...formErrors, 'Invalid root URL']
                return false
            }
        }

        if (maxDepth < 1) {
            formErrors = [...formErrors, 'Max depth must be at least 1']
            return false
        }

        if (maxPages < 1) {
            formErrors = [...formErrors, 'Max pages must be at least 1']
            return false
        }

        return true
    }

    $effect(() => {
        const blacklistChanged =
            JSON.stringify(blacklistPatterns.sort()) !==
            JSON.stringify(originalBlacklistPatterns.sort())

        hasUnsavedChanges =
            enabled !== originalEnabled ||
            rootUrl !== originalRootUrl ||
            maxDepth !== originalMaxDepth ||
            maxPages !== originalMaxPages ||
            respectRobotsTxt !== originalRespectRobotsTxt ||
            includeSubdomains !== originalIncludeSubdomains ||
            privateNetwork !== originalPrivateNetwork ||
            userAgent !== originalUserAgent ||
            blacklistChanged
    })
</script>

<UnsavedChangesGuard dirty={hasUnsavedChanges} bypass={skipUnsavedCheck} />

<svelte:head>
    <title>{data.source.name} - Sources - Omni</title>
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
        {#if enabled}
            <input type="hidden" name="webEnabled" value="on" />
        {/if}
    </Section>

    <Section title="Crawler">
        <WebConnectorForm
            bind:rootUrl
            bind:maxDepth
            bind:maxPages
            bind:respectRobotsTxt
            bind:includeSubdomains
            bind:privateNetwork
            bind:blacklistPatterns
            bind:userAgent
            disabled={!enabled} />
    </Section>

    <SaveBar
        dirty={hasUnsavedChanges}
        saving={isSubmitting}
        onDiscard={() => {
            enabled = originalEnabled
            rootUrl = originalRootUrl
            maxDepth = originalMaxDepth
            maxPages = originalMaxPages
            respectRobotsTxt = originalRespectRobotsTxt
            includeSubdomains = originalIncludeSubdomains
            privateNetwork = originalPrivateNetwork
            blacklistPatterns = [...originalBlacklistPatterns]
            userAgent = originalUserAgent
            formErrors = []
        }} />
</form>
