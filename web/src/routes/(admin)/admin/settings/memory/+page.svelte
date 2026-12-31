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
    <title>Memory - Settings - Admin - Omni</title>
</svelte:head>

<PageContainer width="narrow">
    <PageHeader title="Memory" description="Whether Omni can remember things between chats." />

    <SettingRows>
        <SettingRow
            label="Memory"
            for="workspace-memory"
            description="When off, nobody's chats read or save memory. People can also turn it off for themselves.">
            <Switch
                id="workspace-memory"
                class="cursor-pointer"
                checked={enabled}
                disabled={saving}
                onCheckedChange={setEnabled} />
        </SettingRow>
    </SettingRows>
</PageContainer>
