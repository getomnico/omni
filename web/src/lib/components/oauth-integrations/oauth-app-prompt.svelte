<script lang="ts">
    import type { Snippet } from 'svelte'
    import { invalidateAll } from '$app/navigation'
    import { InlineAlert } from '$lib/components/app'
    import { Button } from '$lib/components/ui/button'
    import type { OAuthAppStatus } from '$lib/types/oauth-app'

    type Props = {
        displayName: string
        status: OAuthAppStatus
        isAdmin: boolean
        /** Sign-in controls to show once people can sign in. */
        children?: Snippet
    }

    let { displayName, status, isAdmin, children }: Props = $props()
</script>

{#if status.state === 'ready'}
    {@render children?.()}
{:else if status.state === 'check_failed'}
    <InlineAlert tone="warning" title="Couldn't check the OAuth app" description="Try again.">
        {#snippet action()}
            <Button
                variant="outline"
                size="sm"
                class="cursor-pointer"
                onclick={() => invalidateAll()}>
                Try again
            </Button>
        {/snippet}
    </InlineAlert>
{:else if isAdmin}
    <InlineAlert
        tone="warning"
        title="Add the {displayName} OAuth app"
        description="People use their own {displayName} account for {displayName} tools. Add the OAuth app first. Then people can sign in.">
        {#snippet action()}
            <Button
                variant="outline"
                size="sm"
                class="cursor-pointer"
                href="/admin/settings/integrations?tab=oauth&provider={encodeURIComponent(
                    status.provider,
                )}">
                Add OAuth app
            </Button>
        {/snippet}
    </InlineAlert>
{:else}
    <InlineAlert
        tone="warning"
        title="{displayName} sign-in is not ready"
        description="Ask an admin to add the {displayName} OAuth app." />
{/if}
