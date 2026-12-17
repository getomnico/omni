<script lang="ts">
    import { toast } from 'svelte-sonner'
    import { Switch } from '$lib/components/ui/switch'
    import * as ToggleGroup from '$lib/components/ui/toggle-group'
    import {
        InlineAlert,
        PageContainer,
        PageHeader,
        Section,
        SettingRow,
        SettingRows,
    } from '$lib/components/app'
    import { postFormAction } from '$lib/utils/form-action'
    import type { PageData } from './$types'

    let { data }: { data: PageData } = $props()

    let doclingEnabled = $state(data.doclingEnabled)
    let qualityPreset = $state(data.qualityPreset)
    let saving = $state(false)

    const presets = [
        { value: 'fast', label: 'Fast' },
        { value: 'balanced', label: 'Balanced' },
        { value: 'quality', label: 'Best' },
    ]

    async function save(
        action: 'updateDocling' | 'updateQualityPreset',
        field: string,
        value: string,
    ): Promise<boolean> {
        saving = true
        const outcome = await postFormAction(action, { [field]: value })
        saving = false
        if (outcome.ok) toast.success('Saved')
        else toast.error(outcome.error)
        return outcome.ok
    }

    async function setDocling(enabled: boolean) {
        doclingEnabled = enabled
        if (!(await save('updateDocling', 'enabled', String(enabled)))) {
            doclingEnabled = data.doclingEnabled
        }
    }

    async function setPreset(value: string) {
        if (!value) return
        qualityPreset = value
        if (!(await save('updateQualityPreset', 'preset', value))) {
            qualityPreset = data.qualityPreset
        }
    }
</script>

<svelte:head>
    <title>Document conversion - Settings - Omni</title>
</svelte:head>

<PageContainer width="narrow">
    <PageHeader
        title="Document conversion"
        description="How Omni turns PDFs, slides and scans into text it can search." />

    <div class="space-y-10">
        {#if doclingEnabled && !data.doclingReachable}
            <InlineAlert
                tone="danger"
                title="Can't reach the extraction service"
                description="Documents fall back to basic text extraction until the Docling service is back."
                details="docker compose logs docling" />
        {/if}

        <Section title="Extraction" description="Changes save as you make them.">
            <SettingRows>
                <SettingRow
                    label="Use AI extraction"
                    for="docling-enabled"
                    description="Reads scans and complex layouts with Docling. Slower than basic extraction.">
                    <Switch
                        id="docling-enabled"
                        checked={doclingEnabled}
                        disabled={saving}
                        onCheckedChange={setDocling} />
                </SettingRow>
                {#if doclingEnabled}
                    <SettingRow
                        label="Extraction quality"
                        description="Fast suits text-heavy documents. Best keeps table and figure images.">
                        <ToggleGroup.Root
                            type="single"
                            value={qualityPreset}
                            disabled={saving}
                            onValueChange={setPreset}
                            aria-label="Extraction quality">
                            {#each presets as preset (preset.value)}
                                <ToggleGroup.Item value={preset.value} class="px-3">
                                    {preset.label}
                                </ToggleGroup.Item>
                            {/each}
                        </ToggleGroup.Root>
                    </SettingRow>
                {/if}
            </SettingRows>
        </Section>
    </div>
</PageContainer>
