<script lang="ts">
    import { enhance } from '$app/forms'
    import { SaveBar, Section, SettingRows, UnsavedChangesGuard } from '$lib/components/app'
    import SourcePauseRow from '$lib/components/sources/source-pause-row.svelte'
    import type { PageProps } from './$types'

    let { data }: PageProps = $props()

    let enabled = $state(data.source.isActive)
    let isSubmitting = $state(false)
    let hasUnsavedChanges = $state(false)
    let skipUnsavedCheck = $state(false)
    let originalEnabled = data.source.isActive

    const config = $derived(
        data.source.config as { customer_ids?: string[]; login_customer_id?: string },
    )
    const customerIds = $derived(config.customer_ids ?? [])

    $effect(() => {
        hasUnsavedChanges = enabled !== originalEnabled
    })
</script>

<UnsavedChangesGuard dirty={hasUnsavedChanges} bypass={skipUnsavedCheck} />

<svelte:head>
    <title>Configure Google Ads - {data.source.name}</title>
</svelte:head>

<form
    method="POST"
    class="space-y-10"
    use:enhance={() => {
        isSubmitting = true
        return async ({ result, update }) => {
            if (result.type === 'redirect') {
                skipUnsavedCheck = true
                hasUnsavedChanges = false
            }

            await update()
            isSubmitting = false
        }
    }}>
    <Section title="Sync">
        <SettingRows>
            <SourcePauseRow bind:enabled />
        </SettingRows>
        <p class="text-muted-foreground mt-3 text-sm">
            Numeric metrics like clicks, impressions, cost, and conversions are not synced into the
            index. Use Google Ads actions to fetch performance data live.
        </p>
    </Section>

    <Section title="Accounts">
        <dl class="space-y-4">
            <div>
                <dt class="text-sm font-medium">Customer IDs</dt>
                <dd class="text-muted-foreground text-sm">
                    {customerIds.length > 0 ? customerIds.join(', ') : 'No customer IDs configured'}
                </dd>
            </div>
            {#if config.login_customer_id}
                <div>
                    <dt class="text-sm font-medium">Manager/login customer ID</dt>
                    <dd class="text-muted-foreground text-sm">{config.login_customer_id}</dd>
                </div>
            {/if}
        </dl>
    </Section>

    <SaveBar
        dirty={hasUnsavedChanges}
        saving={isSubmitting}
        onDiscard={() => {
            enabled = originalEnabled
        }} />
</form>
