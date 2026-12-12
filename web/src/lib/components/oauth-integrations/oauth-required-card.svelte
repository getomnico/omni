<script lang="ts">
    import { onMount } from 'svelte'
    import { Button } from '$lib/components/ui/button'
    import { getSourceIconPath, getSourceDisplayName } from '$lib/utils/icons.js'
    import { SourceType } from '$lib/types.js'
    import type { OAuthRequired } from '$lib/types/message.js'
    import { approvalActionLabel } from '$lib/utils/approval-display.js'
    import { OAUTH_RETURN_KEY } from '$lib/utils/oauth-return.js'

    type Props = {
        oauthRequired: OAuthRequired
        toolName: string
        isAdmin: boolean
        onComplete: () => void
    }

    let { oauthRequired, toolName, isAdmin, onComplete }: Props = $props()

    // Refresh path: the persisted envelope doesn't carry providerConfigured,
    // so the +page.svelte loader defaults it to true. Re-check in the
    // background so the admin-not-configured case still surfaces the
    // disabled-button UI even after a page refresh.
    let effectiveProviderConfigured = $state(oauthRequired.providerConfigured)
    $effect(() => {
        effectiveProviderConfigured = oauthRequired.providerConfigured
        if (oauthRequired.providerConfigured) {
            void fetch(
                `/api/oauth/provider-status?provider=${encodeURIComponent(oauthRequired.provider)}`,
            )
                .then((r) => (r.ok ? r.json() : null))
                .then((body) => {
                    if (body && body.configured === false) {
                        effectiveProviderConfigured = false
                    }
                })
                .catch(() => {})
        }
    })

    const actionLabel = $derived(approvalActionLabel(toolName))

    const iconPath = $derived(getSourceIconPath(oauthRequired.sourceType))
    const displayName = $derived(
        oauthRequired.sourceDisplayName ||
            getSourceDisplayName(oauthRequired.sourceType as SourceType) ||
            oauthRequired.sourceType,
    )

    // Listen for OAuth completion via the existing BroadcastChannel that the
    // /oauth/done page posts to. Same channel powers the existing
    // google-oauth-setup flow, so we get cross-tab signalling for free.
    onMount(() => {
        let ch: BroadcastChannel | null = null
        try {
            ch = new BroadcastChannel('omni-user-auth')
            ch.onmessage = (event) => {
                const data = event.data
                if (
                    data &&
                    typeof data === 'object' &&
                    data.type === 'omni:user-auth-result' &&
                    data.ok === true &&
                    data.sourceId === oauthRequired.sourceId &&
                    data.approvalId === oauthRequired.approvalId
                ) {
                    onComplete()
                }
            }
        } catch {
            // BroadcastChannel unavailable — connection completion will be
            // surfaced after a manual refresh.
        }
        return () => {
            ch?.close()
        }
    })

    function startConnect() {
        const url = new URL(oauthRequired.oauthStartUrl, window.location.origin)
        url.searchParams.set('approval_id', oauthRequired.approvalId)
        url.searchParams.set('chat_id', oauthRequired.chatId)
        const popup = window.open(url.toString(), 'omni_oauth', 'width=560,height=720')
        if (!popup) {
            // Popup blocked: go through the flow in this tab, and have the
            // done page bring the user back to this chat.
            sessionStorage.setItem(OAUTH_RETURN_KEY, window.location.href)
            window.location.href = url.toString()
        }
    }
</script>

<div
    class="dark:bg-card not-prose mt-3 rounded-[10px] border bg-white px-3.5 py-3 shadow-xs"
    data-testid="oauth-required">
    <div class="text-muted-foreground mb-0.5 text-xs">
        {oauthRequired.subagentTitle ? `${oauthRequired.subagentTitle} (sub-agent)` : 'Omni'} needs your
        {displayName} account to
    </div>
    <div class="flex items-center gap-2 text-sm break-words">
        {#if iconPath}
            <img src={iconPath} alt={displayName} class="h-4 w-4 shrink-0" />
        {/if}
        <span class="first-letter:uppercase">{actionLabel}</span>
    </div>
    {#if effectiveProviderConfigured}
        <div class="mt-2.5 flex flex-wrap gap-2">
            <Button size="sm" class="cursor-pointer text-[13px]" onclick={startConnect}>
                Connect {displayName}
            </Button>
        </div>
    {:else}
        <p class="text-muted-foreground mt-2 text-xs">
            An admin must finish setting up the {displayName} integration before this action can run.
            {#if isAdmin}
                <a
                    href="/admin/settings/integrations?tab=oauth"
                    class="text-primary underline underline-offset-2">
                    Configure OAuth Apps
                </a>
            {/if}
        </p>
    {/if}
</div>
