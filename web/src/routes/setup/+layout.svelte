<script lang="ts">
    import { page } from '$app/state'
    import { Button } from '$lib/components/ui/button'
    import { themeStore } from '$lib/themes/store.svelte'

    let { children } = $props()

    const onWelcome = $derived(page.route.id === '/setup')
</script>

<svelte:head>
    <title>Set up {themeStore.current.omniName}</title>
</svelte:head>

<div class="bg-background text-foreground flex h-dvh flex-col">
    <header class="flex h-14 shrink-0 items-center justify-between px-6">
        <div class="flex items-center gap-2">
            <img
                src={themeStore.current.omniLogoLight}
                alt=""
                class="omni-logo-light size-7 rounded-lg" />
            <img
                src={themeStore.current.omniLogoDark}
                alt=""
                class="omni-logo-dark size-7 rounded-lg" />
            <span class="text-lg font-semibold">{themeStore.current.omniName}</span>
        </div>
        {#if !onWelcome}
            <Button href="/" variant="ghost" size="sm" class="text-muted-foreground cursor-pointer">
                Finish later
            </Button>
        {/if}
    </header>
    {@render children()}
</div>
