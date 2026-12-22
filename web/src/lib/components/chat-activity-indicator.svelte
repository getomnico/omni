<script lang="ts">
    import { fade } from 'svelte/transition'
    import { CircleCheck, LoaderCircle } from '@lucide/svelte'

    interface Props {
        state: 'running' | 'unread'
    }

    let { state }: Props = $props()
</script>

<span
    transition:fade={{ duration: 150 }}
    class="pointer-events-none absolute top-1 right-9 flex size-6 items-center justify-center transition-opacity md:right-2 md:group-focus-within/menu-item:opacity-0 md:group-hover/menu-item:opacity-0 md:group-has-[[data-state=open]]/menu-item:opacity-0">
    {#key state}
        <span in:fade={{ duration: 150 }} class="flex">
            {#if state === 'running'}
                <LoaderCircle
                    class="text-muted-foreground size-4 animate-spin"
                    aria-hidden="true" />
                <span class="sr-only">Working</span>
            {:else}
                <CircleCheck class="text-foreground size-4" aria-hidden="true" />
                <span class="sr-only">New reply</span>
            {/if}
        </span>
    {/key}
</span>
