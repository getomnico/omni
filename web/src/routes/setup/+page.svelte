<script lang="ts">
    import { enhance } from '$app/forms'
    import { Button } from '$lib/components/ui/button'
    import {
        connectorFallbackIcon,
        connectorIcon,
        connectorIconInvertsOnDark,
    } from '$lib/connectors/icons'
    import { ArrowRight } from '@lucide/svelte'
    import type { PageProps } from './$types'

    let { data }: PageProps = $props()

    const firstOpen = $derived(data.steps.find((step) => !step.done) ?? data.steps[0])
</script>

{#snippet actions(start: string, leave: string)}
    <div class="mt-8 flex items-center gap-3">
        <Button href="/setup/{firstOpen.id}" size="lg" class="cursor-pointer">
            {start}
            <ArrowRight class="size-4" />
        </Button>
        <form method="POST" action="?/finish" use:enhance>
            <Button
                type="submit"
                variant="ghost"
                size="lg"
                class="text-muted-foreground cursor-pointer">
                {leave}
            </Button>
        </form>
    </div>
{/snippet}

<main class="flex flex-1 items-center justify-center overflow-y-auto px-6 pb-14">
    <div class="w-full max-w-lg">
        {#if data.audience === 'admin'}
            <h1 class="text-3xl font-semibold tracking-tight">Let's set up Omni</h1>
            <p class="text-muted-foreground mt-3 text-base">
                Omni answers questions using your team's apps and documents. Set up these things
                first. You can stop at any point and pick up where you left off.
            </p>
            <ol class="mt-8 space-y-1">
                {#each data.steps as step, i (step.id)}
                    <li class="flex items-start gap-4 rounded-xl px-3 py-3">
                        <span
                            class="text-muted-foreground flex size-7 shrink-0 items-center justify-center rounded-full border text-sm tabular-nums">
                            {i + 1}
                        </span>
                        <span>
                            <span class="block font-medium">
                                {step.title}
                                {#if step.done}
                                    <span class="text-muted-foreground ml-1 text-sm font-normal">
                                        Done
                                    </span>
                                {/if}
                            </span>
                            <span class="text-muted-foreground block text-sm">
                                {step.description}
                            </span>
                        </span>
                    </li>
                {/each}
            </ol>
            {@render actions('Get started', 'Skip setup')}
        {:else}
            <h1 class="text-3xl font-semibold tracking-tight">Welcome to Omni</h1>
            <p class="text-muted-foreground mt-3 text-base">
                Omni answers questions using your company's apps and documents.
                {#if data.providedByOrg.length > 0}
                    Your admin has already connected these, so you can search them right away:
                {/if}
            </p>
            {#if data.providedByOrg.length > 0}
                <ul class="mt-6 flex flex-wrap gap-2">
                    {#each data.providedByOrg as app (app.id)}
                        {@const icon = connectorIcon(app.id)}
                        {@const Fallback = connectorFallbackIcon(app.id)}
                        <li class="flex items-center gap-2 rounded-full border px-3 py-1.5 text-sm">
                            {#if icon}
                                <img
                                    src={icon}
                                    alt=""
                                    class="size-4 {connectorIconInvertsOnDark(app.id)
                                        ? 'dark:invert'
                                        : ''}" />
                            {:else}
                                <Fallback class="text-muted-foreground size-4" />
                            {/if}
                            {app.name}
                        </li>
                    {/each}
                </ul>
            {/if}
            <p class="text-muted-foreground mt-6 text-base">
                You can also connect your own email and files. Only you will see what Omni finds in
                them.
            </p>
            {@render actions('Connect my accounts', 'Start using Omni')}
        {/if}
    </div>
</main>
