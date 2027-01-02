<script lang="ts">
    import type { Snippet } from 'svelte'
    import { invalidateAll } from '$app/navigation'
    import { Button } from '$lib/components/ui/button'
    import type { OAuthAppStatus } from '$lib/types/oauth-app'

    type Props = {
        displayName: string
        status: OAuthAppStatus
        isAdmin: boolean
        /** The sign-in controls, shown only when people can sign in. */
        children: Snippet
    }

    let { displayName, status, isAdmin, children }: Props = $props()
</script>

{#if status.state === 'ready'}
    {@render children()}
{:else if status.state === 'check_failed'}
    <div class="space-y-1">
        <p class="text-sm font-medium">Omni cannot check {displayName} sign-in</p>
        <p class="text-muted-foreground text-sm">Try again.</p>
    </div>
    <Button class="mt-3 cursor-pointer" variant="outline" onclick={() => invalidateAll()}>
        Try again
    </Button>
{:else if isAdmin}
    <div class="space-y-1">
        <p class="text-sm font-medium">Add the {displayName} OAuth app</p>
        <p class="text-muted-foreground text-sm">
            People use their own {displayName} account for {displayName} tools. Add the OAuth app first.
            Then people can sign in.
        </p>
    </div>
    <Button
        class="mt-3 cursor-pointer"
        href="/admin/settings/integrations?tab=oauth&provider={encodeURIComponent(
            status.provider,
        )}">
        Add OAuth app
    </Button>
{:else}
    <div class="space-y-1">
        <p class="text-sm font-medium">{displayName} sign-in is not ready</p>
        <p class="text-muted-foreground text-sm">
            Ask an admin to add the {displayName} OAuth app.
        </p>
    </div>
{/if}
