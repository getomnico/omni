<script lang="ts">
    import type { Snippet } from 'svelte'
    import { themeStore } from '$lib/themes/store.svelte'

    interface Props {
        title: string
        description?: string
        /** An InlineAlert, shown between the description and the form. */
        notice?: Snippet
        children?: Snippet
        footer?: Snippet
    }

    let { title, description, notice, children, footer }: Props = $props()
</script>

<main class="bg-background flex min-h-screen items-center justify-center p-6">
    <div class="w-full max-w-sm">
        <div class="mb-8 flex items-center gap-2">
            <img
                src={themeStore.current.omniLogoLight}
                alt=""
                class="omni-logo-light size-8 rounded-lg" />
            <img
                src={themeStore.current.omniLogoDark}
                alt=""
                class="omni-logo-dark size-8 rounded-lg" />
            <span class="text-lg font-semibold tracking-tight">{themeStore.current.omniName}</span>
        </div>

        <h1 class="text-lg font-semibold">{title}</h1>
        {#if description}
            <p class="text-muted-foreground mt-1 text-sm">{description}</p>
        {/if}

        {#if notice}
            <div class="mt-6">
                {@render notice()}
            </div>
        {/if}

        {#if children}
            <div class="mt-6 space-y-4">
                {@render children()}
            </div>
        {/if}

        {#if footer}
            <p class="text-muted-foreground mt-6 text-sm">
                {@render footer()}
            </p>
        {/if}
    </div>
</main>
