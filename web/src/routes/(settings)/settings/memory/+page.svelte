<script lang="ts">
    import { toast } from 'svelte-sonner'
    import { Button } from '$lib/components/ui/button'
    import * as Select from '$lib/components/ui/select'
    import {
        ConfirmDialog,
        EmptyState,
        InlineAlert,
        List,
        PageContainer,
        PageHeader,
        Section,
        SettingRow,
        SettingRows,
    } from '$lib/components/app'
    import { postFormAction } from '$lib/utils/form-action'
    import type { PageProps } from './$types'

    let { data }: PageProps = $props()

    const modeLabels: Record<string, string> = {
        off: 'Off',
        chat: 'Chat memory',
        full: 'Full memory',
    }

    const MODE_RANK: Record<string, number> = { off: 0, chat: 1, full: 2 }
    const USE_ORG_DEFAULT = '__org_default__'

    const orgCeiling = $derived(data.orgDefault)
    const ceilingRank = $derived(MODE_RANK[orgCeiling] ?? 0)
    const memoryLockedByOrg = $derived(orgCeiling === 'off')
    const orgDefaultLabel = $derived(modeLabels[orgCeiling] ?? orgCeiling)

    // A saved mode above the current ceiling is still stored but capped, so show the cap.
    const initialMode = $derived(
        data.currentMode && (MODE_RANK[data.currentMode] ?? 99) > ceilingRank
            ? orgCeiling
            : (data.currentMode ?? ''),
    )

    let selectedMode = $state<string>(
        data.embedderAvailable && !memoryLockedByOrg ? initialMode : 'off',
    )
    let saving = $state(false)

    const options = $derived(
        [
            {
                value: '',
                label: `Use org default (${orgDefaultLabel})`,
                description: 'Follow the organization-wide setting.',
                rank: -1,
            },
            {
                value: 'off',
                label: 'Off',
                description: 'Omni will not remember anything between sessions.',
                rank: 0,
            },
            {
                value: 'chat',
                label: 'Chat memory',
                description: 'Remember facts from your conversations.',
                rank: 1,
            },
            {
                value: 'full',
                label: 'Full memory',
                description: 'Chat memory plus agent run context.',
                rank: 2,
            },
        ].filter((option) => option.rank <= ceilingRank),
    )
    const selectedOption = $derived(options.find((option) => option.value === selectedMode))

    let deleteTarget = $state<{ id: string } | 'all' | null>(null)
    let deleteOpen = $state(false)

    async function saveMode(value: string) {
        const next = value === USE_ORG_DEFAULT ? '' : value
        const previous = selectedMode
        selectedMode = next
        saving = true
        const outcome = await postFormAction('save', { mode: next })
        saving = false
        if (outcome.ok) {
            toast.success('Saved')
        } else {
            selectedMode = previous
            toast.error(outcome.error)
        }
    }

    async function confirmDelete() {
        const target = deleteTarget
        if (!target) return
        const outcome =
            target === 'all'
                ? await postFormAction('deleteAll')
                : await postFormAction('deleteOne', { memoryId: target.id })
        if (!outcome.ok) throw new Error(outcome.error)
        toast.success(target === 'all' ? 'Memories deleted' : 'Memory deleted')
    }

    const count = $derived(data.memories.length)
</script>

<svelte:head>
    <title>Memory - Settings - Omni</title>
</svelte:head>

<PageContainer width="narrow">
    <PageHeader title="Memory" description="What Omni remembers about you between sessions." />

    <div class="space-y-10">
        {#if !data.embedderAvailable}
            <InlineAlert
                tone="warning"
                title="Memory is unavailable"
                description="Your organization has no embedding provider. Ask an admin to set one up." />
        {:else if memoryLockedByOrg}
            <InlineAlert
                tone="warning"
                title="Memory is off for your organization"
                description="Ask an admin to change the default if you want to use memory." />
        {/if}

        {#if data.embedderAvailable && !memoryLockedByOrg}
            <Section title="Memory mode" description="Changes save as you make them.">
                <SettingRows>
                    <SettingRow
                        label="Mode"
                        for="memory-mode"
                        description={memoryLockedByOrg || !data.embedderAvailable
                            ? undefined
                            : `${selectedOption?.description ?? ''} Your admin allows up to ${orgDefaultLabel}.`}>
                        <Select.Root
                            type="single"
                            disabled={!data.embedderAvailable || memoryLockedByOrg || saving}
                            value={selectedMode || USE_ORG_DEFAULT}
                            onValueChange={saveMode}>
                            <Select.Trigger id="memory-mode">
                                {selectedOption?.label ?? 'Off'}
                            </Select.Trigger>
                            <Select.Content align="end">
                                {#each options as option (option.value)}
                                    <Select.Item value={option.value || USE_ORG_DEFAULT}>
                                        {option.label}
                                    </Select.Item>
                                {/each}
                            </Select.Content>
                        </Select.Root>
                    </SettingRow>
                </SettingRows>
            </Section>
        {/if}

        {#if data.embedderAvailable}
            <Section
                title="Stored memories"
                description="Everything Omni currently remembers about you. Delete anything you don't want kept.">
                {#snippet action()}
                    {#if count > 0}
                        <Button
                            variant="destructive-outline"
                            size="sm"
                            onclick={() => {
                                deleteTarget = 'all'
                                deleteOpen = true
                            }}>
                            Delete all
                        </Button>
                    {/if}
                {/snippet}
                {#if count === 0}
                    <EmptyState
                        size="inline"
                        title="No memories yet"
                        description="Omni adds to this list as it learns from your chats." />
                {:else}
                    <List label="Stored memories">
                        {#each data.memories as memory (memory.id)}
                            <li class="flex items-start justify-between gap-4 px-2 py-3 text-sm">
                                <span class="min-w-0 flex-1 break-words whitespace-pre-wrap">
                                    {memory.memory}
                                </span>
                                <Button
                                    variant="ghost"
                                    size="sm"
                                    onclick={() => {
                                        deleteTarget = { id: memory.id }
                                        deleteOpen = true
                                    }}>
                                    Delete
                                </Button>
                            </li>
                        {/each}
                    </List>
                {/if}
            </Section>
        {/if}
    </div>
</PageContainer>

<ConfirmDialog
    bind:open={deleteOpen}
    title={deleteTarget === 'all' ? 'Delete all memories?' : 'Delete this memory?'}
    description={deleteTarget === 'all'
        ? `Omni forgets all ${count} things it remembers about you. This can't be undone.`
        : "Omni forgets this. This can't be undone."}
    confirmLabel={deleteTarget === 'all' ? 'Delete all memories' : 'Delete memory'}
    destructive
    errorTitle="Couldn't delete"
    onConfirm={confirmDelete} />
