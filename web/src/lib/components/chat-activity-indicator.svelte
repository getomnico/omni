<script lang="ts">
    import { fade } from 'svelte/transition'
    import { CircleAlert, LoaderCircle } from '@lucide/svelte'

    interface Props {
        state: 'running' | 'waiting' | 'unread'
    }

    let { state }: Props = $props()
</script>

<span
    transition:fade={{ duration: 150 }}
    class="can-hover:right-2 can-hover:group-focus-within/menu-item:opacity-0 can-hover:group-hover/menu-item:opacity-0 can-hover:group-has-[[data-state=open]]/menu-item:opacity-0 pointer-events-none absolute top-1 right-9 flex size-6 items-center justify-center transition-opacity">
    {#key state}
        <span in:fade={{ duration: 150 }} class="flex">
            {#if state === 'running'}
                <LoaderCircle
                    class="text-muted-foreground size-4 animate-spin"
                    aria-hidden="true" />
                <span class="sr-only">Working</span>
            {:else if state === 'waiting'}
                <CircleAlert class="text-foreground size-4" aria-hidden="true" />
                <span class="sr-only">Waiting for you</span>
            {:else}
                <span class="bg-faint-foreground size-2 rounded-full" aria-hidden="true"></span>
                <span class="sr-only">New reply</span>
            {/if}
        </span>
    {/key}
</span>
