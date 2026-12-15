<script lang="ts">
    import { Toaster as Sonner, type ToasterProps as SonnerProps } from 'svelte-sonner'
    import { Check, TriangleAlert } from '@lucide/svelte'
    import { themeStore } from '$lib/themes/store.svelte'

    let { ...restProps }: SonnerProps = $props()
</script>

<Sonner
    theme={themeStore.current.colorScheme}
    position="bottom-right"
    offset="1.5rem"
    gap={8}
    duration={4000}
    class="toaster group"
    toastOptions={{
        classes: {
            toast: 'font-sans! flex! w-80! items-center! gap-3! rounded-lg! border! border-border! bg-popover! p-4! text-sm! text-popover-foreground! shadow-md!',
            icon: 'm-0! size-4!',
            title: 'font-normal! leading-5!',
            success: '[&_[data-icon]]:text-success-foreground',
            error: '[&_[data-icon]]:text-danger-foreground',
            description: 'text-muted-foreground!',
            actionButton: 'h-auto! bg-transparent! p-0! text-sm! font-medium! text-link! hover:underline!',
        },
    }}
    style="--normal-bg: var(--popover); --normal-text: var(--popover-foreground); --normal-border: var(--border); --width: 20rem;"
    {...restProps}>
    {#snippet successIcon()}
        <Check class="text-success-foreground size-4" />
    {/snippet}
    {#snippet errorIcon()}
        <TriangleAlert class="text-danger-foreground size-4" />
    {/snippet}
</Sonner>
