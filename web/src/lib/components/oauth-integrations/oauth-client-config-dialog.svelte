<script lang="ts">
    import * as Dialog from '$lib/components/ui/dialog'
    import { Button } from '$lib/components/ui/button'
    import { Input } from '$lib/components/ui/input'
    import { Label } from '$lib/components/ui/label'
    import { toast } from 'svelte-sonner'
    import { invalidateAll } from '$app/navigation'
    import { Check, Copy } from '@lucide/svelte'
    import { copyTextToClipboard } from '$lib/utils'

    interface Props {
        open: boolean
        provider: string
        displayName: string
        configured?: boolean
        registrationRequiresInitialAccessToken?: boolean
        config?: Record<string, unknown>
        redirectUri?: string
        scopes?: string[]
        onSaved?: () => void
        onCancel?: () => void
    }

    let {
        open = false,
        provider,
        displayName,
        configured = false,
        registrationRequiresInitialAccessToken = false,
        config = {},
        redirectUri,
        scopes = [],
        onSaved,
        onCancel,
    }: Props = $props()

    let clientIdOverride = $state<string | null>(null)
    let clientSecret = $state('')
    let registrationInitialAccessToken = $state('')
    let isSaving = $state(false)
    let redirectCopied = $state(false)

    async function copyRedirectUri() {
        if (!redirectUri) return
        try {
            await copyTextToClipboard(redirectUri)
            redirectCopied = true
            setTimeout(() => (redirectCopied = false), 2000)
        } catch {
            toast.error('Failed to copy redirect URI')
        }
    }

    const requiresInitialAccessToken = $derived(registrationRequiresInitialAccessToken)
    const savedClientId = $derived(
        open && typeof config.oauth_client_id === 'string' ? config.oauth_client_id : '',
    )
    const clientId = $derived(clientIdOverride ?? savedClientId)

    async function save() {
        if (
            !clientId.trim() &&
            !(requiresInitialAccessToken && registrationInitialAccessToken.trim())
        ) {
            toast.error(
                `Client ID is required unless ${displayName} dynamic registration is configured`,
            )
            return
        }
        if (
            !configured &&
            !clientSecret.trim() &&
            !(requiresInitialAccessToken && registrationInitialAccessToken.trim())
        ) {
            toast.error(
                `Client secret is required unless ${displayName} dynamic registration is configured`,
            )
            return
        }

        isSaving = true
        try {
            const nextConfig: Record<string, unknown> = { ...config }
            delete nextConfig.oauth_client_secret
            delete nextConfig.oauth_registration_initial_access_token
            if (clientId.trim()) nextConfig.oauth_client_id = clientId.trim()
            else delete nextConfig.oauth_client_id
            if (clientSecret.trim()) {
                nextConfig.oauth_client_secret = clientSecret.trim()
            }
            if (registrationInitialAccessToken.trim()) {
                nextConfig.oauth_registration_initial_access_token =
                    registrationInitialAccessToken.trim()
            }

            const response = await fetch('/api/connector-configs', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ provider, config: nextConfig }),
            })

            if (!response.ok) {
                const body = await response.json().catch(() => null)
                throw new Error(body?.message || 'Failed to save OAuth client')
            }

            toast.success(`${displayName} OAuth client saved`)
            await invalidateAll()
            onSaved?.()
        } catch (error) {
            toast.error(error instanceof Error ? error.message : 'Failed to save OAuth client')
        } finally {
            isSaving = false
        }
    }

    function cancel() {
        clientIdOverride = null
        clientSecret = ''
        registrationInitialAccessToken = ''
        onCancel?.()
    }
</script>

<Dialog.Root {open} onOpenChange={(o) => !o && cancel()}>
    <Dialog.Content class="max-w-lg">
        <Dialog.Header>
            <Dialog.Title>{configured ? 'Edit' : 'Add'} {displayName} OAuth client</Dialog.Title>
            <Dialog.Description>
                Paste the OAuth app client credentials for this integration provider.
            </Dialog.Description>
        </Dialog.Header>

        <div class="space-y-4">
            <div class="text-muted-foreground space-y-3 text-sm">
                {#if provider === 'google'}
                    <p>
                        In Google Cloud, set up the OAuth consent screen with user type
                        <strong class="text-foreground">Internal</strong>. Internal apps are limited
                        to your Google Workspace and don't need Google's app verification.
                    </p>
                    <p>Then create an OAuth client of type Web application.</p>
                {:else}
                    <p>
                        Create an OAuth app with {displayName}, then paste its credentials below.
                    </p>
                {/if}
                {#if redirectUri}
                    <div class="space-y-1">
                        <div class="text-foreground text-xs font-medium">Redirect URL</div>
                        <div class="flex gap-2">
                            <code
                                class="bg-muted text-foreground flex-1 rounded-md px-2 py-1.5 text-xs break-all"
                                >{redirectUri}</code>
                            <Button
                                variant="outline"
                                size="sm"
                                class="cursor-pointer"
                                onclick={copyRedirectUri}>
                                {#if redirectCopied}
                                    <Check class="h-4 w-4 text-green-600" />
                                    Copied
                                {:else}
                                    <Copy class="h-4 w-4" />
                                    Copy
                                {/if}
                            </Button>
                        </div>
                    </div>
                {/if}
                {#if scopes.length > 0}
                    <div class="space-y-1">
                        <div class="text-foreground text-xs font-medium">Scopes to allow</div>
                        <ul class="bg-muted max-h-28 overflow-y-auto rounded-md px-2 py-1.5">
                            {#each scopes as scope (scope)}
                                <li class="text-foreground font-mono text-xs break-all">{scope}</li>
                            {/each}
                        </ul>
                    </div>
                {/if}
            </div>

            <div class="space-y-2">
                <Label for="oauth-client-id">Client ID</Label>
                <Input
                    id="oauth-client-id"
                    value={clientId}
                    oninput={(event) =>
                        (clientIdOverride = (event.currentTarget as HTMLInputElement).value)}
                    placeholder={`Enter ${displayName} client ID`} />
            </div>

            {#if requiresInitialAccessToken}
                <div class="space-y-2">
                    <Label for="oauth-registration-token"
                        >DCR initial access token (optional)</Label>
                    <Input
                        id="oauth-registration-token"
                        type="password"
                        bind:value={registrationInitialAccessToken}
                        placeholder="Required only when enabling dynamic registration" />
                    <p class="text-muted-foreground text-xs">
                        Dynamic Client Registration requires an administrator-issued initial access
                        token. Leave blank when using a pre-created OAuth client.
                    </p>
                </div>
            {/if}

            <div class="space-y-2">
                <Label for="oauth-client-secret">Client secret</Label>
                <Input
                    id="oauth-client-secret"
                    type="password"
                    bind:value={clientSecret}
                    placeholder={configured
                        ? 'Leave blank to keep existing secret'
                        : `Enter ${displayName} client secret`} />
                {#if configured}
                    <p class="text-muted-foreground text-xs">
                        The existing secret is stored securely and is not shown. Enter a new secret
                        only if you want to rotate it.
                    </p>
                {/if}
            </div>
        </div>

        <Dialog.Footer>
            <Button variant="outline" onclick={cancel} class="cursor-pointer">Cancel</Button>
            <Button onclick={save} disabled={isSaving} class="cursor-pointer">
                {isSaving ? 'Saving...' : 'Save'}
            </Button>
        </Dialog.Footer>
    </Dialog.Content>
</Dialog.Root>
