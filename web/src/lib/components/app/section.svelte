<script lang="ts">
    import type { Snippet } from 'svelte'
    import { cn } from '$lib/utils'

    interface Props {
        title: string
        description?: string | Snippet
        action?: Snippet
        id?: string
        class?: string
        children: Snippet
    }

    let { title, description, action, id, class: className, children }: Props = $props()

    const headingId = $derived(id ? `${id}-title` : undefined)
</script>

<section {id} aria-labelledby={headingId} data-slot="section" class={cn(className)}>
    <div class="flex items-start justify-between gap-4">
        <div class="min-w-0">
            <h2 id={headingId} class="text-base font-semibold">{title}</h2>
            {#if description}
                <div class="text-muted-foreground mt-1 text-sm">
                    {#if typeof description === 'string'}
                        {description}
                    {:else}
                        {@render description()}
                    {/if}
                </div>
            {/if}
        </div>
        {#if action}
            <div class="flex shrink-0 items-center gap-2">
                {@render action()}
            </div>
        {/if}
    </div>
    <div class="mt-4">
        {@render children()}
    </div>
</section>
