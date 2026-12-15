<script lang="ts">
    import { Button } from '$lib/components/ui/button/index.js'
    import {
        EmptyState,
        List,
        ListRow,
        PageContainer,
        PageHeader,
        StatusBadge,
    } from '$lib/components/app'
    import * as Switch from '$lib/components/ui/switch/index.js'
    import { Plus, Play, Bot } from '@lucide/svelte'
    import { invalidateAll } from '$app/navigation'
    import { formatSchedule } from '$lib/utils/schedule.js'
    import type { PageData } from './$types.js'

    let { data }: { data: PageData } = $props()

    async function toggleAgent(agentId: string, enabled: boolean) {
        await fetch(`/api/agents/${agentId}`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ isEnabled: !enabled }),
        })
        invalidateAll()
    }

    async function triggerAgent(agentId: string) {
        await fetch(`/api/agents/${agentId}/trigger`, { method: 'POST' })
        invalidateAll()
    }

    function activeLabel(agentId: string): string | null {
        const run = data.activeRuns?.[agentId]
        if (!run) return null
        return run.status === 'pending' ? 'Queued' : 'Running'
    }
</script>

<svelte:head><title>Agents · Omni</title></svelte:head>

<PageContainer>
    <PageHeader title="Agents" description="Background tasks that run on a schedule.">
        {#snippet actions()}
            <Button href="/agents/new"><Plus /> New agent</Button>
        {/snippet}
    </PageHeader>

    {#if data.agents.length === 0}
        <EmptyState
            icon={Bot}
            title="Automate your routine work"
            description="Agents run on a schedule, for tasks like daily summaries, monitoring or reports.">
            {#snippet action()}
                <Button variant="outline" href="/agents/new"><Plus /> New agent</Button>
            {/snippet}
        </EmptyState>
    {:else}
        <List label="Agents">
            {#each data.agents as agent (agent.id)}
                {@const label = activeLabel(agent.id)}
                <ListRow
                    title={agent.name}
                    muted={!agent.isEnabled}
                    meta={formatSchedule(agent.scheduleType, agent.scheduleValue)}
                    href={`/agents/${agent.id}`}>
                    {#snippet icon()}
                        <Bot class="text-muted-foreground size-5" />
                    {/snippet}
                    {#snippet status()}
                        {#if label}
                            <StatusBadge tone="info" {label} />
                        {:else if !agent.isEnabled}
                            <StatusBadge tone="neutral" label="Paused" />
                        {/if}
                    {/snippet}
                    {#snippet trailing()}
                        <Button
                            variant="ghost"
                            size="icon-sm"
                            aria-label={`Run ${agent.name} now`}
                            disabled={!!label}
                            onclick={() => triggerAgent(agent.id)}>
                            <Play />
                        </Button>
                        <Switch.Root
                            aria-label={`${agent.isEnabled ? 'Pause' : 'Resume'} ${agent.name}`}
                            checked={agent.isEnabled}
                            onCheckedChange={() => toggleAgent(agent.id, agent.isEnabled)} />
                    {/snippet}
                </ListRow>
            {/each}
        </List>
    {/if}
</PageContainer>
