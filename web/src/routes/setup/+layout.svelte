<script lang="ts">
    import type { LayoutProps } from './$types'
    import { page } from '$app/state'
    import { resolve } from '$app/paths'
    import { Button } from '$lib/components/ui/button'
    import { themeStore } from '$lib/themes/store.svelte'
    import { Check } from '@lucide/svelte'
    import { cn } from '$lib/utils'

    let { data, children }: LayoutProps = $props()

    const onWelcome = $derived(page.route.id === '/setup')
    const currentStep = $derived(page.params.step)
    // A single step needs no map of where you are.
    const showRail = $derived(data.steps.length > 1)
</script>

<svelte:head>
    <title>Set up {themeStore.current.omniName}</title>
</svelte:head>

<div class="bg-background text-foreground flex h-dvh">
    {#if showRail}
        <aside
            class="bg-sidebar border-sidebar-border hidden w-64 shrink-0 flex-col border-r md:flex">
            <div class="flex h-14 shrink-0 items-center gap-2 px-3">
                {@render logo()}
            </div>
            <nav class="flex-1 overflow-y-auto px-2" aria-label="Setup steps">
                <ol class="space-y-0.5">
                    {#each data.steps as step, i (step.id)}
                        {@const current = step.id === currentStep}
                        <li>
                            <a
                                href={resolve('/setup/[step]', { step: step.id })}
                                aria-current={current ? 'step' : undefined}
                                class={cn(
                                    'text-sidebar-foreground hover:bg-sidebar-accent/60 focus-visible:ring-ring flex h-8 cursor-pointer items-center gap-2 rounded-md px-2 text-sm transition-colors duration-150 outline-none focus-visible:ring-2',
                                    current && 'bg-sidebar-accent font-medium',
                                )}>
                                <span
                                    class="text-muted-foreground flex size-4 shrink-0 items-center justify-center text-xs tabular-nums">
                                    {#if step.done}
                                        <Check class="size-4" role="img" aria-label="Done" />
                                    {:else}
                                        {i + 1}
                                    {/if}
                                </span>
                                <span class="min-w-0 flex-1 truncate">{step.label}</span>
                                {#if step.optional && !step.done}
                                    <span class="text-muted-foreground text-xs font-normal">
                                        Optional
                                    </span>
                                {/if}
                            </a>
                        </li>
                    {/each}
                </ol>
            </nav>
            {#if !onWelcome}
                <div class="shrink-0 p-2">
                    {@render finishLater()}
                </div>
            {/if}
        </aside>
    {/if}

    <div class="flex min-w-0 flex-1 flex-col">
        <header
            class={cn(
                'flex h-14 shrink-0 items-center justify-between gap-4 px-4',
                showRail && 'md:hidden',
            )}>
            <div class="flex items-center gap-2">{@render logo()}</div>
            <!-- With one step, the step's own Skip already does this. -->
            {#if !onWelcome && data.steps.length > 1}
                {@render finishLater()}
            {/if}
        </header>
        {@render children()}
    </div>
</div>

{#snippet logo()}
    <img src={themeStore.current.omniLogoLight} alt="" class="omni-logo-light size-6 rounded-md" />
    <img src={themeStore.current.omniLogoDark} alt="" class="omni-logo-dark size-6 rounded-md" />
    <span class="text-lg font-semibold tracking-tight">{themeStore.current.omniName}</span>
{/snippet}

{#snippet finishLater()}
    <!-- Leaving keeps the reminder on the home page until setup is finished. -->
    <Button href={resolve('/')} variant="ghost" size="sm" class="text-muted-foreground">
        Finish later
    </Button>
{/snippet}
