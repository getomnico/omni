<script lang="ts">
    import * as Dialog from '$lib/components/ui/dialog'
    import { Button } from '$lib/components/ui/button'
    import { Input } from '$lib/components/ui/input'
    import { Label } from '$lib/components/ui/label'
    import { Checkbox } from '$lib/components/ui/checkbox'
    import {
        AuthType,
        SourceType,
        type GitHubSourceConfig,
        type GitHubCredentials,
    } from '$lib/types'
    import { toast } from 'svelte-sonner'

    interface Props {
        open: boolean
        oauthConfigured?: boolean
        onSuccess?: () => void
        onCancel?: () => void
    }

    let { open = false, oauthConfigured = false, onSuccess, onCancel }: Props = $props()

    let authMode = $state<'oauth' | 'token' | null>(null)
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

    // The OAuth app is registered for github.com only, so a custom API URL means a token.
    let effectiveMode = $derived.by(() => {
        if (apiUrl.trim()) return 'token'
        return authMode ?? (oauthConfigured ? 'oauth' : 'token')
    })

    async function createSource(): Promise<{ id: string }> {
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
                sourceType: SourceType.GITHUB,
                config,
            }),
        })

        if (!sourceResponse.ok) {
            throw new Error('Failed to create GitHub source')
        }
        return await sourceResponse.json()
    }

    async function handleSubmit() {
        isSubmitting = true
        try {
            if (effectiveMode === 'oauth') {
                const source = await createSource()
                const returnTo = encodeURIComponent(
                    '/admin/settings/integrations?success=connected',
                )
                window.location.href = `/api/oauth/start?source_id=${source.id}&flow=org_source&return_to=${returnTo}`
                return
            }

            if (!token.trim()) {
                throw new Error('Personal access token is required')
            }

            const source = await createSource()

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

            toast.success('GitHub connected successfully!')

            reset()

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

    function reset() {
        authMode = null
        token = ''
        apiUrl = ''
        includeDiscussions = true
        includeForks = false
        readOnly = false
    }

    function handleCancel() {
        reset()
        if (onCancel) {
            onCancel()
        }
    }
</script>

<Dialog.Root {open} onOpenChange={(o) => !o && handleCancel()}>
    <Dialog.Content class="max-w-2xl">
        <Dialog.Header>
            <Dialog.Title>Connect GitHub</Dialog.Title>
            <Dialog.Description>
                Set up your GitHub integration to index repositories, issues, PRs, and discussions.
            </Dialog.Description>
        </Dialog.Header>

        <div class="space-y-4">
            {#if effectiveMode === 'oauth'}
                <p class="text-muted-foreground text-sm">
                    You will sign in to GitHub and approve access. Omni syncs with your account's
                    access, and each person connects their own account before chat can make changes
                    as them.
                </p>
            {:else}
                {#if !oauthConfigured}
                    <p
                        class="rounded-md border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
                        To sign in with GitHub instead, add a GitHub OAuth app under OAuth app
                        clients first. Chat needs it to make changes as each person.
                    </p>
                {/if}
                <div class="space-y-2">
                    <Label for="github-token">Personal Access Token</Label>
                    <Input
                        id="github-token"
                        bind:value={token}
                        placeholder="ghp_..."
                        type="password"
                        required />
                    <p class="text-muted-foreground text-sm">
                        Create a token at
                        <!-- eslint-disable-next-line svelte/no-navigation-without-resolve -- external URL -->
                        <a
                            href={tokenSettingsUrl}
                            target="_blank"
                            class="text-blue-600 hover:underline"
                            >GitHub Settings &rarr; Developer settings &rarr; Personal access tokens</a
                        >. Requires <code>repo</code> and <code>read:org</code> scopes.
                    </p>
                </div>
            {/if}

            {#if oauthConfigured && !apiUrl.trim()}
                <button
                    type="button"
                    class="cursor-pointer text-sm text-blue-600 hover:underline"
                    onclick={() => (authMode = effectiveMode === 'oauth' ? 'token' : 'oauth')}>
                    {effectiveMode === 'oauth'
                        ? 'Use a personal access token instead'
                        : 'Sign in with GitHub instead'}
                </button>
            {/if}

            <div class="space-y-2">
                <Label for="github-api-url">API URL (optional)</Label>
                <Input
                    id="github-api-url"
                    bind:value={apiUrl}
                    placeholder="https://api.github.com" />
                <p class="text-muted-foreground text-sm">
                    Leave blank for github.com. For GitHub Enterprise Server use
                    https://&lt;host&gt;/api/v3.
                </p>
            </div>

            <div class="flex items-center gap-2">
                <Checkbox
                    id="include-discussions"
                    bind:checked={includeDiscussions}
                    class="cursor-pointer" />
                <Label for="include-discussions" class="cursor-pointer">Include Discussions</Label>
                <p class="text-muted-foreground text-sm">
                    Index GitHub Discussions in addition to issues and PRs
                </p>
            </div>

            <div class="flex items-center gap-2">
                <Checkbox id="include-forks" bind:checked={includeForks} class="cursor-pointer" />
                <Label for="include-forks" class="cursor-pointer">Include Forks</Label>
                <p class="text-muted-foreground text-sm">Also index forked repositories</p>
            </div>

            <div class="flex items-center gap-2">
                <Checkbox id="read-only" bind:checked={readOnly} class="cursor-pointer" />
                <Label for="read-only" class="cursor-pointer">Read-only mode</Label>
                <p class="text-muted-foreground text-sm">
                    Only allow read operations (no creating issues, PRs, etc.)
                </p>
            </div>
        </div>

        <Dialog.Footer>
            <Button variant="outline" onclick={handleCancel} class="cursor-pointer">Cancel</Button>
            <Button onclick={handleSubmit} disabled={isSubmitting} class="cursor-pointer">
                {isSubmitting
                    ? 'Connecting...'
                    : effectiveMode === 'oauth'
                      ? 'Continue with GitHub'
                      : 'Connect'}
            </Button>
        </Dialog.Footer>
    </Dialog.Content>
</Dialog.Root>
