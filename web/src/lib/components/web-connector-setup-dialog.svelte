<script lang="ts">
    import { ConnectorSheet, Section } from '$lib/components/app'
    import globeLogo from '$lib/images/icons/globe.svg'
    import { toast } from 'svelte-sonner'
    import type { WebSourceConfig } from '$lib/types'
    import WebConnectorForm from '$lib/components/web-connector-form.svelte'

    interface Props {
        open: boolean
        onSuccess?: () => void
        onCancel?: () => void
    }

    let { open = false, onSuccess, onCancel }: Props = $props()

    let rootUrl = $state('')
    let maxDepth = $state(10)
    let maxPages = $state(100000)
    let respectRobotsTxt = $state(true)
    let includeSubdomains = $state(false)
    let privateNetwork = $state(false)
    let blacklistPatterns = $state<string[]>([])
    let userAgent = $state('')
    let isSubmitting = $state(false)

    function validateUrl(url: string): boolean {
        try {
            const parsed = new URL(url)
            return parsed.protocol === 'http:' || parsed.protocol === 'https:'
        } catch {
            return false
        }
    }

    async function handleSubmit() {
        if (!rootUrl.trim()) {
            toast.error('Root URL is required')
            return
        }

        if (!validateUrl(rootUrl)) {
            toast.error('Please enter a valid HTTP or HTTPS URL')
            return
        }

        if (maxDepth < 1) {
            toast.error('Max depth must be at least 1')
            return
        }

        if (maxPages < 1) {
            toast.error('Max pages must be at least 1')
            return
        }

        isSubmitting = true
        try {
            const config: WebSourceConfig = {
                root_url: rootUrl.trim(),
                max_depth: maxDepth,
                max_pages: maxPages,
                respect_robots_txt: respectRobotsTxt,
                include_subdomains: includeSubdomains,
                private_network: privateNetwork,
                blacklist_patterns: blacklistPatterns,
                user_agent: userAgent.trim() || null,
            }

            // Create source with config (no credentials needed for web connector)
            // Web sources are created active since there's no additional configuration needed
            const sourceResponse = await fetch('/api/sources', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    scope: 'org',
                    name: `Web: ${new URL(rootUrl).hostname}`,
                    sourceType: 'web',
                    config: config,
                    isActive: true,
                }),
            })

            if (!sourceResponse.ok) {
                const error = await sourceResponse.text()
                throw new Error(error || 'Failed to create web source')
            }

            const source = await sourceResponse.json()

            // Trigger initial sync
            const syncResponse = await fetch(`/api/sources/${source.id}/sync`, {
                method: 'POST',
                headers: { 'content-type': 'application/json' },
                body: JSON.stringify({}),
            })

            if (!syncResponse.ok) {
                console.warn('Failed to start initial sync, but source was created')
            }

            toast.success('Web source connected successfully!')
            onSuccess?.()
        } catch (error: any) {
            console.error('Error setting up web connector:', error)
            toast.error(error.message || 'Failed to set up web connector')
        } finally {
            isSubmitting = false
        }
    }

    function resetForm() {
        rootUrl = ''
        maxDepth = 10
        maxPages = 100000
        respectRobotsTxt = true
        includeSubdomains = false
        privateNetwork = false
        blacklistPatterns = []
        userAgent = ''
    }

    function handleCancel() {
        resetForm()
        onCancel?.()
    }
</script>

<ConnectorSheet
    {open}
    title="Add website"
    logo={globeLogo}
    description="Crawls a website and indexes its pages."
    submitLabel="Add source"
    submitting={isSubmitting}
    onSubmit={handleSubmit}
    onCancel={handleCancel}>
    <Section title="1. Configure the crawl">
        <WebConnectorForm
            bind:rootUrl
            bind:maxDepth
            bind:maxPages
            bind:respectRobotsTxt
            bind:includeSubdomains
            bind:privateNetwork
            bind:blacklistPatterns
            bind:userAgent
            disabled={isSubmitting} />
    </Section>
</ConnectorSheet>
