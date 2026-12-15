<script lang="ts">
    import { AuthShell } from '$lib/components/app'
    import { Button } from '$lib/components/ui/button/index.js'
</script>

<svelte:head>
    <title>Link expired - Omni</title>
</svelte:head>

<AuthShell
    title="This link has expired"
    description="Sign-in links work once and expire after 15 minutes.">
    <Button href="/auth/request-magic-link" size="lg" class="w-full">Email me a new link</Button>

    {#snippet footer()}
        <a href="/login" class="text-link hover:underline">Back to sign in</a>
    {/snippet}
</AuthShell>
