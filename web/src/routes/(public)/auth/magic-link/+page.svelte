<script lang="ts">
    import { LoaderCircle } from '@lucide/svelte'
    import { AuthShell } from '$lib/components/app'
    import { Button } from '$lib/components/ui/button/index.js'
    import type { PageProps } from './$types'

    const { data }: PageProps = $props()
</script>

<svelte:head>
    <title>{data.expired ? 'Link expired' : 'Signing in'} - Omni</title>
</svelte:head>

{#if data.expired}
    <AuthShell
        title="This link has expired"
        description="Sign-in links work once and expire after 15 minutes.">
        <Button href="/auth/request-magic-link" size="lg" class="w-full">
            Email me a new link
        </Button>

        {#snippet footer()}
            <a href="/login" class="text-link hover:underline">Back to sign in</a>
        {/snippet}
    </AuthShell>
{:else}
    <AuthShell title="Signing you in" description="One moment.">
        <LoaderCircle class="text-muted-foreground size-5 animate-spin" aria-hidden="true" />
    </AuthShell>
{/if}
