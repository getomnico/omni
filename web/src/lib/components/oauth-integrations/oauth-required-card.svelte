<script lang="ts">
    import { onMount } from 'svelte'
    import { Check, CornerDownRight, ExternalLink, LoaderCircle, Lock } from '@lucide/svelte'
    import { Button } from '$lib/components/ui/button'
    import { getSourceIconPath, getSourceDisplayName } from '$lib/utils/icons.js'
    import { SourceType } from '$lib/types.js'
    import type { OAuthRequired } from '$lib/types/message.js'
    import { approvalActionLabel } from '$lib/utils/approval-display.js'
    import { OAUTH_RETURN_KEY } from '$lib/utils/oauth-return.js'
    import { openConnectorOAuth } from '$lib/oauth/connect'

    type Props = {
        oauthRequired: OAuthRequired
        toolName: string
        isAdmin: boolean
        onComplete: () => void
    }

    let { oauthRequired, toolName, isAdmin, onComplete }: Props = $props()

    type Phase =
        | { kind: 'idle' }
        | { kind: 'waiting' }
        | { kind: 'connected' }
        | { kind: 'failed'; message: string | null }
    let phase = $state<Phase>({ kind: 'idle' })

    // Refresh path: the persisted envelope doesn't carry providerConfigured,
    // so the +page.svelte loader defaults it to true. Re-check in the
    // background so the admin-not-configured case still surfaces after a
    // page refresh.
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

    // The /oauth/done page posts the result on this channel, from the popup
    // or from this tab after a redirect.
    onMount(() => {
        let ch: BroadcastChannel | null = null
        try {
            ch = new BroadcastChannel('omni-user-auth')
            ch.onmessage = (event) => {
                const data = event.data
                if (
                    !data ||
                    typeof data !== 'object' ||
                    data.type !== 'omni:user-auth-result' ||
                    data.sourceId !== oauthRequired.sourceId ||
                    data.approvalId !== oauthRequired.approvalId
                ) {
                    return
                }
                if (data.ok === true) {
                    phase = { kind: 'connected' }
                    onComplete()
                } else {
                    phase = {
                        kind: 'failed',
                        message: typeof data.message === 'string' ? data.message : null,
                    }
                }
            }
        } catch {
            // BroadcastChannel unavailable: the result shows after a refresh.
        }
        return () => {
            ch?.close()
        }
    })

    async function startConnect() {
        const url = new URL(oauthRequired.oauthStartUrl, window.location.origin)
        url.searchParams.set('approval_id', oauthRequired.approvalId)
        url.searchParams.set('chat_id', oauthRequired.chatId)
        const inDesktop = Boolean(window.omniDesktop)
        if (inDesktop) phase = { kind: 'waiting' }
        const result = await openConnectorOAuth(url.toString(), (startUrl) => {
            const popup = window.open(startUrl, 'omni_oauth', 'width=560,height=720')
            if (!popup) {
                // Popup blocked: go through the flow in this tab, and have the
                // done page bring the user back to this chat.
                sessionStorage.setItem(OAUTH_RETURN_KEY, window.location.href)
                window.location.href = startUrl
                return
            }
            phase = { kind: 'waiting' }
        })
        if (!inDesktop) return
        if (result?.ok) {
            phase = { kind: 'connected' }
            onComplete()
        } else if (result) {
            phase = { kind: 'failed', message: result.message }
        } else {
            phase = { kind: 'idle' }
        }
    }
</script>

{#snippet asker()}
    {#if oauthRequired.subagentTitle}
        <span class="text-foreground font-medium"
            ><CornerDownRight
                class="text-muted-foreground mr-0.5 inline size-3.5 align-[-2px]" />{oauthRequired.subagentTitle}</span>
    {:else}
        Omni
    {/if}
{/snippet}

{#snippet row(title: string, sub: import('svelte').Snippet, actions?: import('svelte').Snippet)}
    <div class="flex items-start gap-2.5 py-[9px] pr-2.5 pl-3">
        <div class="mt-0.5 flex size-4 shrink-0 items-center justify-center">
            {#if phase.kind === 'waiting'}
                <LoaderCircle class="text-muted-foreground size-3.5 animate-spin" />
            {:else if iconPath}
                <img src={iconPath} alt="" class="size-4" />
            {/if}
        </div>
        <div class="min-w-0 flex-1">
            <div class="truncate text-sm leading-5 font-medium">{title}</div>
            <div class="text-muted-foreground truncate text-[12.5px] leading-[18px]">
                {@render sub()}
            </div>
        </div>
        {#if actions}
            <div class="mt-[5px] flex shrink-0 items-center gap-1.5">{@render actions()}</div>
        {/if}
    </div>
{/snippet}

{#snippet needSub()}
    {@render asker()} needs your account to {actionLabel}.
{/snippet}
{#snippet connectButton(label: string)}
    <Button size="sm" class="h-7 cursor-pointer px-2.5 text-[12.5px]" onclick={startConnect}
        >{label}</Button>
{/snippet}

{#snippet idleActions()}{@render connectButton('Connect')}{/snippet}
{#snippet retryActions()}{@render connectButton('Try again')}{/snippet}
{#snippet waitingSub()}Finish in the window that just opened.{/snippet}
{#snippet waitingActions()}
    <Button
        size="sm"
        variant="ghost"
        class="text-muted-foreground h-7 cursor-pointer px-2 text-[12.5px]"
        onclick={() => (phase = { kind: 'idle' })}>Cancel</Button>
    <Button
        size="sm"
        variant="outline"
        class="bg-card h-7 cursor-pointer px-2.5 text-[12.5px]"
        onclick={startConnect}>Open again</Button>
{/snippet}
{#snippet failedSub()}
    {phase.kind === 'failed' && phase.message
        ? phase.message
        : `The sign-in was cancelled, or ${displayName} returned an error.`}
{/snippet}
{#snippet memberSub()}Ask an admin to finish setup.{/snippet}
{#snippet memberActions()}
    <span
        class="bg-warning text-warning-foreground mt-px inline-flex items-center gap-1 rounded-full px-2 text-[11.5px] leading-5 font-medium">
        <Lock class="size-3" />Admin only
    </span>
{/snippet}
{#snippet adminSub()}Add an OAuth app so people can connect their own accounts.{/snippet}
{#snippet adminActions()}
    <Button
        size="sm"
        variant="outline"
        class="bg-card h-7 cursor-pointer px-2.5 text-[12.5px]"
        href="/admin/settings/integrations?tab=oauth">
        Finish setup <ExternalLink class="size-3" />
    </Button>
{/snippet}

{#if phase.kind === 'connected'}
    <div
        class="text-muted-foreground not-prose mt-3 flex h-[34px] items-center gap-2 rounded-[10px] border px-3 text-[13px]">
        <Check class="text-success-foreground size-3.5" />
        <span class="truncate"
            ><span class="text-foreground font-medium">{displayName} connected</span> · continuing</span>
    </div>
{:else}
    <div
        class="bg-card not-prose mt-3 overflow-hidden rounded-[10px] border shadow-xs"
        data-testid="oauth-required">
        {#if !effectiveProviderConfigured}
            {@render row(
                `${displayName} isn’t set up for personal accounts yet`,
                isAdmin ? adminSub : memberSub,
                isAdmin ? adminActions : memberActions,
            )}
        {:else if phase.kind === 'waiting'}
            {@render row(
                `Waiting for you to sign in to ${displayName}`,
                waitingSub,
                waitingActions,
            )}
        {:else if phase.kind === 'failed'}
            {@render row(`${displayName} sign-in didn’t finish`, failedSub, retryActions)}
        {:else}
            {@render row(`Connect ${displayName} to continue`, needSub, idleActions)}
        {/if}
    </div>
{/if}
