<script lang="ts">
    import { DropdownMenu as DropdownMenuPrimitive } from 'bits-ui'
    import type { Snippet } from 'svelte'
    import { cn, type WithoutChildrenOrChild } from '$lib/utils.js'

    let {
        ref = $bindable(null),
        class: className,
        children,
        variant = 'default',
        ...restProps
    }: WithoutChildrenOrChild<DropdownMenuPrimitive.ItemProps> & {
        children: Snippet
        variant?: 'default' | 'destructive'
    } = $props()
</script>

<DropdownMenuPrimitive.Item
    bind:ref
    data-slot="dropdown-menu-item"
    data-variant={variant}
    class={cn(
        'focus:bg-accent focus:text-accent-foreground data-[variant=destructive]:text-danger-foreground data-[variant=destructive]:focus:bg-danger data-[variant=destructive]:focus:text-danger-foreground relative flex h-8 cursor-pointer select-none items-center gap-2 rounded-md px-2 text-sm outline-hidden transition-colors duration-150 data-[variant=default]:[&_svg:not([class*="text-"])]:text-muted-foreground data-[variant=destructive]:[&_svg]:text-danger-foreground data-[disabled]:pointer-events-none data-[disabled]:opacity-50 [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*="size-"])]:size-4',
        className,
    )}
    {...restProps}
>
    {@render children?.()}
</DropdownMenuPrimitive.Item>
