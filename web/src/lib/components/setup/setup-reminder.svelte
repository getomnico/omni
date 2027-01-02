<script lang="ts">
    import { enhance } from '$app/forms'
    import { resolve } from '$app/paths'
    import { Button } from '$lib/components/ui/button'
    import * as Tooltip from '$lib/components/ui/tooltip'
    import type { SetupStep } from '$lib/setup/types'
    import { X } from '@lucide/svelte'

    let { steps }: { steps: SetupStep[] } = $props()

    const doneCount = $derived(steps.filter((step) => step.done).length)
    const nextStep = $derived(steps.find((step) => !step.done) ?? steps[0])
</script>

<section
    aria-label="Setup"
    class="border-border mt-8 flex w-full max-w-2xl items-center gap-4 rounded-lg border p-4">
    <div class="min-w-0 flex-1">
        <h2 class="text-muted-foreground text-sm font-medium">Finish setting up Omni</h2>
        <p class="text-muted-foreground text-sm">
            {doneCount} of {steps.length} steps done. Next: {nextStep.title}.
        </p>
    </div>
    <Button href={resolve('/setup/[step]', { step: nextStep.id })} variant="outline" size="sm">
        Continue setup
    </Button>
    <form method="POST" action="/setup?/finish" use:enhance>
        <Tooltip.Provider>
            <Tooltip.Root>
                <Tooltip.Trigger>
                    {#snippet child({ props })}
                        <Button
                            {...props}
                            type="submit"
                            variant="ghost"
                            size="icon-sm"
                            class="text-muted-foreground"
                            aria-label="Dismiss setup reminder">
                            <X class="size-4" />
                        </Button>
                    {/snippet}
                </Tooltip.Trigger>
                <Tooltip.Content>Dismiss setup reminder</Tooltip.Content>
            </Tooltip.Root>
        </Tooltip.Provider>
    </form>
</section>
