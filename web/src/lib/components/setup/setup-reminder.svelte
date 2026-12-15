<script lang="ts">
    import { enhance } from '$app/forms'
    import { Button } from '$lib/components/ui/button'
    import type { SetupStep } from '$lib/setup/types'
    import { ArrowRight, X } from '@lucide/svelte'

    let { steps }: { steps: SetupStep[] } = $props()

    const doneCount = $derived(steps.filter((step) => step.done).length)
    const nextStep = $derived(steps.find((step) => !step.done) ?? steps[0])
</script>

<section
    aria-label="Setup"
    class="mt-8 flex w-full max-w-2xl items-center gap-4 rounded-xl border px-4 py-3">
    <div class="min-w-0 flex-1">
        <h2 class="text-sm font-semibold">Finish setting up Omni</h2>
        <p class="text-muted-foreground text-sm">
            {doneCount} of {steps.length} steps done. Next: {nextStep.title}.
        </p>
    </div>
    <Button href="/setup/{nextStep.id}" size="sm" class="cursor-pointer">
        Continue setup <ArrowRight class="size-4" />
    </Button>
    <form method="POST" action="/setup?/finish" use:enhance>
        <Button
            type="submit"
            variant="ghost"
            size="icon"
            class="text-muted-foreground size-8 cursor-pointer"
            aria-label="Dismiss setup reminder">
            <X class="size-4" />
        </Button>
    </form>
</section>
