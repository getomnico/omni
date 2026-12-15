<script lang="ts">
    import { enhance } from '$app/forms'
    import { resolve } from '$app/paths'
    import { Button } from '$lib/components/ui/button'
    import { setupStepComponent } from '$lib/setup/components'
    import { ArrowLeft, ArrowRight, Check } from '@lucide/svelte'
    import type { PageProps } from './$types'

    let { data }: PageProps = $props()

    const index = $derived(data.steps.findIndex((step) => step.id === data.stepId))
    const step = $derived(data.steps[index])
    const previous = $derived(index > 0 ? data.steps[index - 1] : null)
    const next = $derived(index < data.steps.length - 1 ? data.steps[index + 1] : null)
    const StepComponent = $derived(setupStepComponent(data.stepId))
</script>

{#snippet forward(kind: 'skip' | 'continue', enabled: boolean)}
    {@const variant = kind === 'skip' ? 'ghost' : 'default'}
    {@const tone = kind === 'skip' ? 'text-muted-foreground' : ''}
    {#if next}
        <Button
            href={enabled ? `/setup/${next.id}` : undefined}
            disabled={!enabled}
            {variant}
            class="cursor-pointer {tone}">
            {kind === 'skip' ? 'Skip' : 'Continue'}
            {#if kind === 'continue'}<ArrowRight class="size-4" />{/if}
        </Button>
    {:else if kind === 'skip'}
        <!-- Leaving from the last step without finishing keeps the home page reminder. -->
        <Button href="/" {variant} class="cursor-pointer {tone}">Skip</Button>
    {:else}
        <form method="POST" action="/setup?/finish" use:enhance>
            <Button type="submit" disabled={!enabled} class="cursor-pointer">
                Start using Omni <ArrowRight class="size-4" />
            </Button>
        </form>
    {/if}
{/snippet}

<div class="flex min-h-0 flex-1">
    {#if data.steps.length > 1}
        <nav class="hidden w-72 shrink-0 px-4 pt-8 md:block" aria-label="Setup steps">
            <ol class="space-y-0.5">
                {#each data.steps as item, i (item.id)}
                    {@const current = item.id === data.stepId}
                    <li>
                        <a
                            href={resolve('/setup/[step]', { step: item.id })}
                            aria-current={current ? 'step' : undefined}
                            class="flex cursor-pointer items-center gap-3 rounded-lg px-3 py-2 text-sm transition-colors {current
                                ? 'bg-muted font-medium'
                                : 'hover:bg-foreground/5'} {!item.done && !current
                                ? 'text-muted-foreground'
                                : ''}">
                            <span
                                class="flex size-6 shrink-0 items-center justify-center rounded-full border text-xs tabular-nums {current
                                    ? 'bg-primary text-primary-foreground border-primary'
                                    : item.done
                                      ? 'bg-foreground/10 border-transparent'
                                      : ''}">
                                {#if item.done && !current}
                                    <Check class="size-3.5" strokeWidth={3} />
                                {:else}
                                    {i + 1}
                                {/if}
                            </span>
                            <span class="min-w-0 flex-1 truncate">{item.label}</span>
                            {#if item.optional && !item.done}
                                <span class="text-muted-foreground text-xs">Optional</span>
                            {/if}
                        </a>
                    </li>
                {/each}
            </ol>
        </nav>
    {/if}

    <div class="flex min-w-0 flex-1 flex-col">
        <main class="min-h-0 flex-1 overflow-y-auto px-6 pt-8 pb-6">
            <div class="mx-auto w-full max-w-2xl">
                {#if data.steps.length > 1}
                    <p class="text-muted-foreground mb-2 text-sm md:hidden">
                        Step {index + 1} of {data.steps.length}
                    </p>
                {/if}
                {#if StepComponent}
                    {#key data.stepId}
                        <StepComponent data={data.stepData} done={step.done} />
                    {/key}
                {/if}
            </div>
        </main>

        <footer class="shrink-0 border-t px-6 py-4">
            <div class="mx-auto flex w-full max-w-2xl items-center gap-3">
                <Button
                    href={previous ? `/setup/${previous.id}` : '/setup'}
                    variant="ghost"
                    class="cursor-pointer">
                    <ArrowLeft class="size-4" /> Back
                </Button>
                <span class="flex-1"></span>
                {#if step.done}
                    {@render forward('continue', true)}
                {:else}
                    {@render forward('skip', true)}
                    {@render forward('continue', false)}
                {/if}
            </div>
        </footer>
    </div>
</div>
