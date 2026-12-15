<script lang="ts">
    import { Checkbox as CheckboxPrimitive } from 'bits-ui'
    import CheckIcon from '@lucide/svelte/icons/check'
    import MinusIcon from '@lucide/svelte/icons/minus'
    import { cn, type WithoutChildrenOrChild } from '$lib/utils.js'

    let {
        ref = $bindable(null),
        checked = $bindable(false),
        indeterminate = $bindable(false),
        class: className,
        ...restProps
    }: WithoutChildrenOrChild<CheckboxPrimitive.RootProps> = $props()
</script>

<CheckboxPrimitive.Root
    bind:ref
    data-slot="checkbox"
    class={cn(
        'border-input data-[state=checked]:bg-primary data-[state=checked]:text-primary-foreground data-[state=checked]:border-primary focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background aria-invalid:border-destructive peer flex size-4 shrink-0 cursor-pointer items-center justify-center rounded-sm border transition-colors duration-150 outline-none disabled:cursor-not-allowed disabled:opacity-50',
        className,
    )}
    bind:checked
    bind:indeterminate
    {...restProps}
>
    {#snippet children({ checked, indeterminate })}
        <div data-slot="checkbox-indicator" class="text-current transition-none">
            {#if checked}
                <CheckIcon class="size-3" />
            {:else if indeterminate}
                <MinusIcon class="size-3" />
            {/if}
        </div>
    {/snippet}
</CheckboxPrimitive.Root>
