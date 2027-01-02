<script lang="ts">
    import { enhance } from '$app/forms'
    import { Input } from '$lib/components/ui/input'
    import * as RadioGroup from '$lib/components/ui/radio-group'
    import { Label } from '$lib/components/ui/label'
    import { Field, InlineAlert, SaveBar, Section } from '$lib/components/app'
    import type { DarwinboxSourceConfig } from '$lib/types'
    import type { PageProps } from './$types'

    let { data, form }: PageProps = $props()
    const config = data.source.config as DarwinboxSourceConfig
    const authorization = config.authorization ?? {}
    const initialParticipantMode: 'all' | 'allowlist' =
        authorization.participant_mode === 'allowlist' ||
        (!authorization.participant_mode && (authorization.participant_emails?.length ?? 0) > 0)
            ? 'allowlist'
            : 'all'
    const initialParticipantEmails = (authorization.participant_emails ?? []).join(', ')

    let participantMode = $state<'all' | 'allowlist'>(initialParticipantMode)
    let participantEmails = $state(initialParticipantEmails)
    let isSubmitting = $state(false)

    const hasUnsavedChanges = $derived(
        participantMode !== initialParticipantMode ||
            participantEmails !== initialParticipantEmails,
    )
</script>

<svelte:head><title>{data.source.name} - Sources - Omni</title></svelte:head>

<form
    method="POST"
    class="space-y-10"
    use:enhance={() => {
        isSubmitting = true
        return async ({ update }) => {
            await update({ reset: false })
            isSubmitting = false
        }
    }}>
    {#if form?.message}
        <InlineAlert
            tone="danger"
            title="Couldn't save the configuration"
            description={form.message} />
    {/if}

    <Section
        title="Action participants"
        description="Leave as everyone to let any authenticated organization member invoke Darwinbox actions.">
        <div class="space-y-4">
            <RadioGroup.Root bind:value={participantMode} name="participant_mode">
                <div class="flex items-start space-x-3">
                    <RadioGroup.Item value="all" id="participants-all" />
                    <Label for="participants-all">Everyone (default)</Label>
                </div>
                <div class="flex items-start space-x-3">
                    <RadioGroup.Item value="allowlist" id="participants-allowlist" />
                    <Label for="participants-allowlist">Only specific people</Label>
                </div>
            </RadioGroup.Root>

            {#if participantMode === 'allowlist'}
                <Field
                    label="Approved participant emails"
                    id="participant-emails"
                    help="Separate addresses with commas.">
                    {#snippet children({ describedBy })}
                        <Input
                            id="participant-emails"
                            name="participant_emails"
                            bind:value={participantEmails}
                            aria-describedby={describedBy} />
                    {/snippet}
                </Field>
            {/if}
        </div>
    </Section>

    <SaveBar
        dirty={hasUnsavedChanges}
        saving={isSubmitting}
        onDiscard={() => {
            participantMode = initialParticipantMode
            participantEmails = initialParticipantEmails
        }} />
</form>
