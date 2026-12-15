<script lang="ts">
    import { House } from '@lucide/svelte'
    import { Button } from '$lib/components/ui/button'
    import EmptyState from './empty-state.svelte'

    interface Props {
        status: number
        /** Shown under the title. Never a raw payload. */
        description?: string
    }

    let { status, description }: Props = $props()

    const title = $derived(
        status === 404
            ? 'Page not found'
            : status === 403
              ? "You don't have access"
              : 'Something went wrong',
    )
    const fallbackDescription = $derived(
        status === 404
            ? "The page you're looking for doesn't exist or has moved."
            : status === 403
              ? 'Ask an admin if you think you should have access.'
              : 'Try again in a moment. If it keeps happening, tell your admin.',
    )
</script>

<div class="flex min-h-full items-center justify-center">
    <h1 class="sr-only">{title}</h1>
    <EmptyState icon={House} {title} description={description ?? fallbackDescription}>
        {#snippet action()}
            <Button href="/">Back to Omni</Button>
        {/snippet}
    </EmptyState>
</div>
