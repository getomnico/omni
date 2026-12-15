<script lang="ts">
    import { enhance } from '$app/forms'
    import { page } from '$app/state'
    import { onMount } from 'svelte'
    import { AuthShell, InlineAlert } from '$lib/components/app'
    import { Button } from '$lib/components/ui/button/index.js'

    const RESEND_DELAY_SECONDS = 60

    const email = $derived(page.url.searchParams.get('email'))

    let secondsLeft = $state(RESEND_DELAY_SECONDS)
    let sendError = $state<string | null>(null)
    let sentAgain = $state(false)

    onMount(() => {
        const timer = setInterval(() => {
            secondsLeft = Math.max(0, secondsLeft - 1)
        }, 1000)
        return () => clearInterval(timer)
    })
</script>

<svelte:head>
    <title>Check your email - Omni</title>
</svelte:head>

<AuthShell
    title="Check your email"
    description={email
        ? `Omni sent a sign-in link to ${email}. It expires in 15 minutes.`
        : 'Omni sent you a sign-in link. It expires in 15 minutes.'}>
    {#snippet notice()}
        {#if sendError}
            <InlineAlert tone="danger" title={sendError} />
        {:else if sentAgain}
            <InlineAlert tone="info" title="Sent a new link." />
        {/if}
    {/snippet}

    <form
        method="POST"
        action="/auth/request-magic-link"
        use:enhance={() => {
            return async ({ result }) => {
                secondsLeft = RESEND_DELAY_SECONDS
                sentAgain = false
                if (result.type === 'failure') {
                    const message = result.data?.error
                    sendError =
                        typeof message === 'string' ? message : 'The link could not be sent.'
                } else if (result.type === 'error') {
                    sendError = result.error.message
                } else {
                    sendError = null
                    sentAgain = true
                }
            }
        }}>
        {#if email}
            <input type="hidden" name="email" value={email} />
        {/if}
        <Button
            type="submit"
            variant="outline"
            size="lg"
            class="w-full"
            disabled={!email || secondsLeft > 0}>
            {secondsLeft > 0 ? `Send again in ${secondsLeft}s` : 'Send again'}
        </Button>
    </form>

    {#snippet footer()}
        <a href="/auth/request-magic-link" class="text-link hover:underline">
            Use a different email
        </a>
    {/snippet}
</AuthShell>
