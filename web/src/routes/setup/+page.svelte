<script lang="ts">
    import { enhance } from '$app/forms'
    import { resolve } from '$app/paths'
    import {
        List,
        ListRow,
        PageContainer,
        PageHeader,
        Section,
        SourceLogo,
    } from '$lib/components/app'
    import { Button } from '$lib/components/ui/button'
    import { connectorFallbackIcon, connectorIcon } from '$lib/connectors/icons'
    import { Check } from '@lucide/svelte'
    import type { PageProps } from './$types'

    let { data }: PageProps = $props()

    const firstOpen = $derived(data.steps.find((step) => !step.done) ?? data.steps[0])
    const isAdmin = $derived(data.audience === 'admin')
</script>

<main class="min-h-0 flex-1 overflow-y-auto">
    <PageContainer width="narrow">
        {#if isAdmin}
            <PageHeader
                title="Set up Omni"
                description="Omni answers questions using your team's apps and documents. These steps get it ready. You can stop at any point and pick up where you left off." />
            <List label="Setup steps">
                {#each data.steps as step, i (step.id)}
                    <ListRow
                        title={step.title}
                        meta={step.description}
                        href={resolve('/setup/[step]', { step: step.id })}>
                        {#snippet icon()}
                            <span
                                class="text-muted-foreground flex size-5 items-center justify-center text-sm tabular-nums">
                                {#if step.done}
                                    <Check class="size-4" role="img" aria-label="Done" />
                                {:else}
                                    {i + 1}
                                {/if}
                            </span>
                        {/snippet}
                    </ListRow>
                {/each}
            </List>
            {@render actions(
                data.steps.some((step) => step.done) ? 'Continue setup' : 'Get started',
                'Skip setup',
            )}
        {:else}
            <PageHeader
                title="Welcome to Omni"
                description="Omni answers questions using your company's apps and documents. You can also connect your own email and files. Only you see what Omni finds in them." />
            {#if data.providedByOrg.length > 0}
                <Section
                    title="Ready to search"
                    description="Your admin has already added these sources.">
                    <List>
                        {#each data.providedByOrg as source (source.id)}
                            {@const logo = connectorIcon(source.id)}
                            {@const Fallback = connectorFallbackIcon(source.id)}
                            <ListRow title={source.name}>
                                {#snippet icon()}
                                    {#if logo}
                                        <SourceLogo src={logo} />
                                    {:else}
                                        <Fallback class="text-muted-foreground size-5" />
                                    {/if}
                                {/snippet}
                            </ListRow>
                        {/each}
                    </List>
                </Section>
            {/if}
            {@render actions('Connect your accounts', 'Start using Omni')}
        {/if}
    </PageContainer>
</main>

{#snippet actions(start: string, leave: string)}
    <div class="mt-8 flex items-center gap-2">
        <Button href={resolve('/setup/[step]', { step: firstOpen.id })}>{start}</Button>
        <form method="POST" action="?/finish" use:enhance>
            <Button type="submit" variant="ghost" class="text-muted-foreground">{leave}</Button>
        </form>
    </div>
{/snippet}
