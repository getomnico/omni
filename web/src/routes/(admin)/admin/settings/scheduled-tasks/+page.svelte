<script lang="ts">
    import { toast } from 'svelte-sonner'
    import { Switch } from '$lib/components/ui/switch'
    import { PageContainer, PageHeader, SettingRow, SettingRows } from '$lib/components/app'
    import { postFormAction } from '$lib/utils/form-action'
    import type { PageProps } from './$types'

    let { data }: PageProps = $props()

    let saving = $state(false)
    let enabled = $derived(data.enabled)

    async function setEnabled(next: boolean) {
        enabled = next
        saving = true
        const outcome = await postFormAction('save', { enabled: String(next) })
        saving = false
        if (outcome.ok) toast.success('Saved')
        else {
            enabled = data.enabled
            toast.error(outcome.error)
        }
    }
</script>

<svelte:head>
    <title>Scheduled tasks - Settings - Admin - Omni</title>
</svelte:head>

<PageContainer width="narrow">
    <PageHeader
        title="Scheduled tasks"
        description="Whether people can have Omni do things for them at set times." />

    <SettingRows>
        <SettingRow
            label="Scheduled tasks"
            for="scheduled-tasks"
            description="When off, nobody's tasks run. Runs that already started still finish, and the tasks are kept for when you turn this back on.">
            <Switch
                id="scheduled-tasks"
                class="cursor-pointer"
                checked={enabled}
                disabled={saving}
                onCheckedChange={setEnabled} />
        </SettingRow>
    </SettingRows>
</PageContainer>
