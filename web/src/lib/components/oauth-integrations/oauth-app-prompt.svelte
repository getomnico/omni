<script lang="ts">
    import type { Snippet } from 'svelte'
    import { invalidateAll } from '$app/navigation'
    import { InlineAlert } from '$lib/components/app'
    import { Button } from '$lib/components/ui/button'
    import { missingOAuthAppMessage } from '$lib/oauth/app-message'
    import type { OAuthAppStatus } from '$lib/types/oauth-app'

    type Props = {
        /** Null when no admin has to add an app. */
        status: OAuthAppStatus | null
        isAdmin: boolean
        onRetry?: () => void
        /** What to show once people can sign in. */
        children?: Snippet
    }

    let { status, isAdmin, onRetry = () => void invalidateAll(), children }: Props = $props()
</script>

{#if status === null || status.state === 'ready'}
    {@render children?.()}
{:else if status.state === 'check_failed'}
    <InlineAlert tone="warning" title="Couldn't check the OAuth app" description="Try again.">
        {#snippet action()}
            <Button variant="outline" size="sm" class="cursor-pointer" onclick={onRetry}>
                Try again
            </Button>
        {/snippet}
    </InlineAlert>
{:else}
    {@const message = missingOAuthAppMessage(status.displayName, isAdmin)}
    {@const href = status.settingsHref}
    {#snippet addApp()}
        <Button variant="outline" size="sm" class="cursor-pointer" {href}>Add OAuth app</Button>
    {/snippet}
    <InlineAlert
        tone="warning"
        title={message.title}
        description={message.description}
        action={isAdmin ? addApp : undefined} />
{/if}
