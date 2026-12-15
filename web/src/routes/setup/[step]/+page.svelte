<script lang="ts">
    import { enhance } from '$app/forms'
    import { resolve } from '$app/paths'
    import { PageContainer, PageHeader } from '$lib/components/app'
    import { Button } from '$lib/components/ui/button'
    import { setupStepComponent } from '$lib/setup/components'
    import { ArrowLeft } from '@lucide/svelte'
    import type { PageProps } from './$types'

    let { data }: PageProps = $props()

    const index = $derived(data.steps.findIndex((step) => step.id === data.stepId))
    const step = $derived(data.steps[index])
    const previous = $derived(index > 0 ? data.steps[index - 1] : null)
    const next = $derived(index < data.steps.length - 1 ? data.steps[index + 1] : null)
    const StepComponent = $derived(setupStepComponent(data.stepId))
    const backHref = $derived(
        previous ? resolve('/setup/[step]', { step: previous.id }) : resolve('/setup'),
    )
</script>

<main class="min-h-0 flex-1 overflow-y-auto">
    <PageContainer width="narrow">
        <PageHeader title={step.title} description={step.description} />
        {#if StepComponent}
            {#key data.stepId}
                <StepComponent data={data.stepData} done={step.done} />
            {/key}
        {/if}
    </PageContainer>
</main>

<footer class="border-border shrink-0 border-t">
    <PageContainer width="narrow" class="flex items-center gap-2 py-4 md:py-4">
        <!-- The negative margin lines the arrow up with the content column. -->
        <Button href={backHref} variant="ghost" class="mr-auto -ml-4">
            <ArrowLeft class="size-4" />
            Back
        </Button>
        {#if data.steps.length > 1}
            <span class="text-muted-foreground mr-2 text-sm tabular-nums">
                Step {index + 1} of {data.steps.length}
            </span>
        {/if}
        <!-- Until the step is done its own content holds the primary action, so the way on is "Skip". -->
        {#if next}
            <Button
                href={resolve('/setup/[step]', { step: next.id })}
                variant={step.done ? 'default' : 'outline'}>
                {step.done ? 'Continue' : 'Skip'}
            </Button>
        {:else if step.done}
            <form method="POST" action="/setup?/finish" use:enhance>
                <Button type="submit">Start using Omni</Button>
            </form>
        {:else}
            <!-- Skipping the last step leaves setup unfinished, so the home page keeps its reminder. -->
            <Button href={resolve('/')} variant="outline">Skip</Button>
        {/if}
    </PageContainer>
</footer>
