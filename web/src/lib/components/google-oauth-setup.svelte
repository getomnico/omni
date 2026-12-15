<script lang="ts">
    import { ConnectorSheet, Section, SourceLogo, StatusBadge } from '$lib/components/app'
    import googleLogo from '$lib/images/icons/google.svg'
    import { openConnectorOAuth } from '$lib/oauth/connect'
    import { Checkbox } from '$lib/components/ui/checkbox'
    import { toast } from 'svelte-sonner'
    import googleDriveLogo from '$lib/images/icons/google-drive.svg'
    import gmailLogo from '$lib/images/icons/gmail.svg'

    interface Props {
        open: boolean
        connectedSourceTypes?: string[]
        coveredSourceTypes?: string[]
        onSuccess?: () => void
        onCancel?: () => void
        /** Where to land after Google sends the person back. Defaults to the Integrations page. */
        returnTo?: string
    }

    let {
        open = false,
        connectedSourceTypes = [],
        coveredSourceTypes = [],
        onSuccess,
        onCancel,
        returnTo,
    }: Props = $props()

    let driveAlreadyConnected = $derived(connectedSourceTypes.includes('google_drive'))
    let gmailAlreadyConnected = $derived(connectedSourceTypes.includes('gmail'))
    let driveCovered = $derived(coveredSourceTypes.includes('google_drive'))
    let gmailCovered = $derived(coveredSourceTypes.includes('gmail'))

    let connectDrive = $state(true)
    let connectGmail = $state(true)
    let isSubmitting = $state(false)
    let driveSelected = $derived(connectDrive && !driveCovered)
    let gmailSelected = $derived(connectGmail && !gmailCovered)

    async function handleConnect() {
        if (!driveSelected && !gmailSelected) {
            toast.error('Please select at least one service to connect')
            return
        }

        isSubmitting = true

        const serviceTypes = []
        if (driveSelected) serviceTypes.push('google_drive')
        if (gmailSelected) serviceTypes.push('gmail')

        const returnParam = returnTo ? `&return_to=${encodeURIComponent(returnTo)}` : ''
        void openConnectorOAuth(
            `/api/oauth/start?source_types=${serviceTypes.join(',')}${returnParam}`,
            (url) => (window.location.href = url),
        )
    }

    function handleCancel() {
        connectDrive = true
        connectGmail = true
        onCancel?.()
    }
</script>

<ConnectorSheet
    {open}
    title="Add Google"
    logo={googleLogo}
    description="Choose which Google services to connect. You will be sent to Google to authorize read-only access to your own data."
    submitLabel="Continue to Google"
    submitting={isSubmitting}
    submitDisabled={(!driveSelected && !gmailSelected) ||
        ((driveAlreadyConnected || driveCovered) && (gmailAlreadyConnected || gmailCovered))}
    onSubmit={handleConnect}
    onCancel={handleCancel}>
    <Section title="1. Choose services">
        <div class="space-y-3">
            <label
                class="flex items-center gap-3 rounded-lg border p-3 {driveAlreadyConnected ||
                driveCovered
                    ? 'opacity-60'
                    : 'hover:bg-muted/50 cursor-pointer'}">
                <Checkbox
                    bind:checked={connectDrive}
                    disabled={driveAlreadyConnected || driveCovered} />
                <SourceLogo src={googleDriveLogo} size={5} />
                <div class="flex-1">
                    <div class="flex items-center gap-2">
                        <span class="font-medium">Google Drive</span>
                        {#if driveCovered}
                            <StatusBadge tone="neutral" label="Provided by your organization" />
                        {:else if driveAlreadyConnected}
                            <StatusBadge tone="info" label="Already connected" />
                        {/if}
                    </div>
                    <div class="text-muted-foreground text-sm">
                        Index your Drive documents, spreadsheets and presentations. You will choose
                        the folders after connecting.
                    </div>
                </div>
            </label>
            <label
                class="flex items-center gap-3 rounded-lg border p-3 {gmailAlreadyConnected ||
                gmailCovered
                    ? 'opacity-60'
                    : 'hover:bg-muted/50 cursor-pointer'}">
                <Checkbox
                    bind:checked={connectGmail}
                    disabled={gmailAlreadyConnected || gmailCovered} />
                <SourceLogo src={gmailLogo} size={5} />
                <div class="flex-1">
                    <div class="flex items-center gap-2">
                        <span class="font-medium">Gmail</span>
                        {#if gmailCovered}
                            <StatusBadge tone="neutral" label="Provided by your organization" />
                        {:else if gmailAlreadyConnected}
                            <StatusBadge tone="info" label="Already connected" />
                        {/if}
                    </div>
                    <div class="text-muted-foreground text-sm">
                        Index your email threads and conversations.
                    </div>
                </div>
            </label>
        </div>
    </Section>
</ConnectorSheet>
