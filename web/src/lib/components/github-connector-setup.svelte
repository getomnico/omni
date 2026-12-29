<script lang="ts">
    import { ConnectorSheet, Field, Section } from '$lib/components/app'
    import githubLogo from '$lib/images/icons/github.svg'
    import { Input } from '$lib/components/ui/input'
    import { Checkbox } from '$lib/components/ui/checkbox'
    import { AuthType, type GitHubSourceConfig, type GitHubCredentials } from '$lib/types'
    import { toast } from 'svelte-sonner'

    interface Props {
        open: boolean
        onSuccess?: () => void
        onCancel?: () => void
    }

    let { open = false, onSuccess, onCancel }: Props = $props()

    let token = $state('')
    let apiUrl = $state('')
    let includeDiscussions = $state(true)
    let includeForks = $state(false)
    let readOnly = $state(false)
    let isSubmitting = $state(false)

    let tokenSettingsUrl = $derived.by(() => {
        try {
            const url = new URL(apiUrl.trim())
            return url.hostname === 'api.github.com'
                ? 'https://github.com/settings/tokens'
                : `${url.origin}/settings/tokens`
        } catch {
            return 'https://github.com/settings/tokens'
        }
    })

    async function handleSubmit() {
        isSubmitting = true
        try {
            if (!token.trim()) {
                throw new Error('Personal access token is required')
            }

            const trimmedApiUrl = apiUrl.trim()
            if (trimmedApiUrl && !/^https?:\/\//i.test(trimmedApiUrl)) {
                throw new Error('API URL must start with https://')
            }

            const config: GitHubSourceConfig = {
                include_discussions: includeDiscussions,
                include_forks: includeForks,
                read_only: readOnly,
                ...(trimmedApiUrl ? { api_url: trimmedApiUrl } : {}),
            }

            const sourceResponse = await fetch('/api/sources', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    scope: 'org',
                    name: 'GitHub',
                    sourceType: 'github',
                    isActive: true,
                    config,
                }),
            })

            if (!sourceResponse.ok) {
                throw new Error('Failed to create GitHub source')
            }

            const source = await sourceResponse.json()

            const credentialsResponse = await fetch('/api/service-credentials', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    sourceId: source.id,
                    provider: 'github',
                    authType: AuthType.BEARER_TOKEN,
                    credentials: { token } satisfies GitHubCredentials,
                }),
            })

            if (!credentialsResponse.ok) {
                throw new Error('Failed to create GitHub service credentials')
            }

            toast.success('GitHub added')

            token = ''
            apiUrl = ''
            includeDiscussions = true
            includeForks = false
            readOnly = false

            if (onSuccess) {
                onSuccess()
            }
        } catch (error: any) {
            console.error('Error setting up GitHub:', error)
            toast.error(error.message || 'Failed to set up GitHub')
        } finally {
            isSubmitting = false
        }
    }

    function handleCancel() {
        token = ''
        apiUrl = ''
        includeDiscussions = true
        includeForks = false
        readOnly = false
        if (onCancel) {
            onCancel()
        }
    }
</script>

<ConnectorSheet
    {open}
    title="Add GitHub"
    logo={githubLogo}
    description="Indexes repositories, issues, pull requests and discussions."
    submitLabel="Add source"
    submitting={isSubmitting}
    onSubmit={handleSubmit}
    onCancel={handleCancel}>
    <Section title="1. Create a personal access token">
        <p class="text-muted-foreground text-sm">
            Create a token in your
            <!-- eslint-disable-next-line svelte/no-navigation-without-resolve -- external URL -->
            <a
                href={tokenSettingsUrl}
                target="_blank"
                rel="noreferrer"
                class="text-link hover:underline">GitHub token settings</a
            >. It needs the <code>repo</code> and <code>read:org</code> scopes.
        </p>
    </Section>
    <Section title="2. Paste credentials">
        <div class="space-y-4">
            <Field label="Personal access token" id="github-token">
                {#snippet children({ describedBy })}
                    <Input
                        id="github-token"
                        bind:value={token}
                        placeholder="ghp_..."
                        type="password"
                        autocomplete="off"
                        aria-describedby={describedBy}
                        required />
                {/snippet}
            </Field>
            <Field
                label="API URL"
                id="github-api-url"
                optional
                help="Leave blank for github.com. For GitHub Enterprise Server use https://<host>/api/v3.">
                {#snippet children({ describedBy })}
                    <Input
                        id="github-api-url"
                        bind:value={apiUrl}
                        placeholder="https://api.github.com"
                        aria-describedby={describedBy} />
                {/snippet}
            </Field>
            <div class="flex items-start gap-2">
                <Checkbox
                    id="include-discussions"
                    bind:checked={includeDiscussions}
                    class="mt-0.5" />
                <div class="flex flex-col gap-1">
                    <label for="include-discussions" class="text-sm font-medium">
                        Include discussions
                    </label>
                    <p class="text-muted-foreground text-sm">
                        Index discussions in addition to issues and pull requests.
                    </p>
                </div>
            </div>
            <div class="flex items-start gap-2">
                <Checkbox id="include-forks" bind:checked={includeForks} class="mt-0.5" />
                <div class="flex flex-col gap-1">
                    <label for="include-forks" class="text-sm font-medium">Include forks</label>
                    <p class="text-muted-foreground text-sm">Also index forked repositories.</p>
                </div>
            </div>
            <div class="flex items-start gap-2">
                <Checkbox id="read-only" bind:checked={readOnly} class="mt-0.5" />
                <div class="flex flex-col gap-1">
                    <label for="read-only" class="text-sm font-medium">Read-only mode</label>
                    <p class="text-muted-foreground text-sm">
                        Only allow read operations, such as no creating issues or pull requests.
                    </p>
                </div>
            </div>
        </div>
    </Section>
</ConnectorSheet>
