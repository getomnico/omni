<script lang="ts">
    import { toast } from 'svelte-sonner'
    import { Switch } from '$lib/components/ui/switch'
    import { PageContainer, PageHeader, SettingRow, SettingRows } from '$lib/components/app'
    import MemoryManager from '$lib/components/memory/memory-manager.svelte'
    import { postFormAction } from '$lib/utils/form-action'
    import type { PageProps } from './$types'

    let { data }: PageProps = $props()

    let saving = $state(false)
    let enabled = $derived(data.enabled)

    async function setEnabled(next: boolean) {
        enabled = next
        saving = true
        const outcome = await postFormAction('save', { mode: next ? 'on' : 'off' })
        saving = false
        if (outcome.ok) toast.success('Saved')
        else {
            enabled = data.enabled
            toast.error(outcome.error)
        }
    }
</script>

<svelte:head>
    <title>Memory - Settings - Omni</title>
</svelte:head>

<PageContainer width="narrow">
    <PageHeader title="Memory" description="What Omni remembers about you between chats." />

    <div class="space-y-10">
        <SettingRows>
            <SettingRow
                label="Use memory"
                for="memory-enabled"
                description={data.workspaceAllowsMemory
                    ? 'When off, Omni neither reads nor saves memory. What is saved stays until you delete it.'
                    : 'Memory is off for your workspace. Only admins can change this.'}>
                <Switch
                    id="memory-enabled"
                    class="cursor-pointer"
                    checked={enabled}
                    disabled={!data.workspaceAllowsMemory || saving}
                    onCheckedChange={setEnabled} />
            </SettingRow>
        </SettingRows>

        <MemoryManager
            data={data.memory}
            projects={data.projects}
            projectFilter={data.projectFilter}
            timezone={data.timezone} />
    </div>
</PageContainer>
