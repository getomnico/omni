<script lang="ts">
    import { deserialize, enhance } from '$app/forms'
    import { invalidateAll } from '$app/navigation'
    import { KeyRound, Monitor, Smartphone } from '@lucide/svelte'
    import { toast } from 'svelte-sonner'
    import { Button } from '$lib/components/ui/button'
    import * as Dialog from '$lib/components/ui/dialog'
    import { Input } from '$lib/components/ui/input'
    import {
        ConfirmDialog,
        CopyField,
        Field,
        InlineAlert,
        List,
        ListRow,
        PageContainer,
        PageHeader,
        Section,
        SettingRow,
        SettingRows,
        StatusBadge,
    } from '$lib/components/app'
    import { addPasskey } from '$lib/passkeys'
    import { formatRelativeTime } from '$lib/utils/source-status'
    import { formatDate } from '$lib/utils/datetime'
    import { copyTextToClipboard } from '$lib/utils'
    import { postFormAction } from '$lib/utils/form-action'
    import type { PageProps } from './$types'

    let { data }: PageProps = $props()

    const METHOD_LABELS: Record<string, string> = {
        password: 'password',
        magic_link: 'email link',
        passkey: 'passkey',
        google: 'Google',
        okta: 'Okta',
        entra: 'Microsoft',
        sign_in_token: 'sign-in link',
        desktop: 'desktop app',
    }

    // Authenticator setup
    let totpOpen = $state(false)
    let totpSetup = $state<{ secret: string; qrSvg: string } | null>(null)
    let totpCode = $state('')
    let totpError = $state<string | null>(null)
    let totpSaving = $state(false)

    // Recovery codes shown once, after they're made
    let recoveryCodes = $state<string[] | null>(null)

    let confirmRemoveTotp = $state(false)
    let confirmNewCodes = $state(false)
    let passkeyToRemove = $state<{ id: string; name: string } | null>(null)
    let confirmRemovePasskey = $state(false)
    let confirmSignOutOthers = $state(false)
    let addingPasskey = $state(false)

    // Password
    let passwordOpen = $state(false)
    let passwordSaving = $state(false)
    let passwordError = $state<string | null>(null)

    const otherSessions = $derived(data.sessions.filter((session) => !session.current))

    async function openTotpSetup() {
        totpError = null
        totpCode = ''
        totpSetup = null
        totpOpen = true
        const response = await fetch('?/startTotp', {
            method: 'POST',
            body: new FormData(),
            headers: { 'x-sveltekit-action': 'true' },
        })
        const result = deserialize<{ totpSetup: { secret: string; qrSvg: string } }, never>(
            await response.text(),
        )
        if (result.type === 'success' && result.data) totpSetup = result.data.totpSetup
        else totpError = "Couldn't start setup. Try again."
    }

    async function runAction(action: string, fields: Record<string, string> = {}) {
        const outcome = await postFormAction(action, fields)
        if (!outcome.ok) throw new Error(outcome.error)
        if (outcome.message) toast.success(outcome.message)
    }

    async function regenerateCodes() {
        const response = await fetch('?/regenerateRecoveryCodes', {
            method: 'POST',
            body: new FormData(),
            headers: { 'x-sveltekit-action': 'true' },
        })
        const result = deserialize<{ recoveryCodes: string[] }, { error: string }>(
            await response.text(),
        )
        if (result.type === 'success' && result.data) {
            recoveryCodes = result.data.recoveryCodes
            await invalidateAll()
            return
        }
        throw new Error(
            result.type === 'failure' && result.data ? result.data.error : "That didn't work",
        )
    }

    async function startAddPasskey() {
        addingPasskey = true
        const outcome = await addPasskey()
        addingPasskey = false
        if (!outcome.ok) {
            if (outcome.error) toast.error(outcome.error)
            return
        }
        toast.success(`Added ${outcome.value.name}`)
        if (outcome.value.recoveryCodes) recoveryCodes = outcome.value.recoveryCodes
        await invalidateAll()
    }

    function downloadCodes(codes: string[]) {
        const blob = new Blob(
            [
                `Omni recovery codes\n\nEach code works once. Keep them somewhere safe.\n\n${codes.join('\n')}\n`,
            ],
            { type: 'text/plain' },
        )
        const url = URL.createObjectURL(blob)
        const link = document.createElement('a')
        link.href = url
        link.download = 'omni-recovery-codes.txt'
        link.click()
        URL.revokeObjectURL(url)
    }

    function sessionMeta(session: (typeof data.sessions)[number]): string {
        const parts: string[] = []
        if (session.method) parts.push(`Signed in with ${METHOD_LABELS[session.method]}`)
        if (session.ip) parts.push(session.ip)
        if (session.current) parts.push('Active now')
        else if (session.lastSeenAt) parts.push(`Active ${formatRelativeTime(session.lastSeenAt)}`)
        return parts.length > 0
            ? parts.join(' · ')
            : 'Signed in before Omni recorded session details'
    }

    function isPhone(device: string): boolean {
        return device.endsWith('iOS') || device.endsWith('Android')
    }
</script>

<svelte:head>
    <title>Security - Settings - Omni</title>
</svelte:head>

<PageContainer width="narrow">
    <PageHeader title="Security" description="How you sign in, and where you're signed in." />

    <div class="space-y-10">
        {#if data.setupRequired}
            <InlineAlert
                tone="warning"
                title="Your admin requires two-step verification"
                description="Set up an authenticator app or a passkey to keep using Omni." />
        {/if}

        {#if data.canChangePassword}
            <Section title="Password">
                <SettingRows>
                    <SettingRow label="Password" description="Use at least 8 characters.">
                        <Button
                            variant="outline"
                            size="sm"
                            class="cursor-pointer"
                            onclick={() => (passwordOpen = true)}>
                            Change password
                        </Button>
                    </SettingRow>
                </SettingRows>
            </Section>
        {/if}

        {#if data.localSignIn}
            <Section
                title="Two-step verification"
                description="Ask for a second step when you sign in with a password or email link. Google, Okta and Microsoft sign-ins use their own.">
                <SettingRows>
                    <SettingRow
                        label="Authenticator app"
                        description="Six-digit codes from an app such as 1Password, Google Authenticator or Authy.">
                        {#snippet icon()}
                            <Smartphone class="text-muted-foreground size-4" aria-hidden="true" />
                        {/snippet}
                        {#if data.totp}
                            <StatusBadge tone="neutral" label="On" />
                            <Button
                                variant="outline"
                                size="sm"
                                class="cursor-pointer"
                                disabled={!data.canManageFactors}
                                onclick={() => (confirmRemoveTotp = true)}>
                                Remove
                            </Button>
                        {:else}
                            <Button
                                variant="outline"
                                size="sm"
                                class="cursor-pointer"
                                onclick={openTotpSetup}>
                                Set up
                            </Button>
                        {/if}
                    </SettingRow>
                    {#if data.twoFactorOn}
                        <SettingRow
                            label="Recovery codes"
                            description={`${data.recoveryCodesLeft} of 10 left. Each one signs you in once if you lose your phone and passkeys.`}>
                            <Button
                                variant="outline"
                                size="sm"
                                class="cursor-pointer"
                                disabled={!data.canManageFactors}
                                onclick={() => (confirmNewCodes = true)}>
                                Create new codes
                            </Button>
                        </SettingRow>
                    {/if}
                </SettingRows>
            </Section>

            <Section
                title="Passkeys"
                description="Sign in with your fingerprint, face or device PIN instead of a password. A passkey also works as your second step.">
                {#snippet action()}
                    <Button
                        variant="outline"
                        size="sm"
                        class="cursor-pointer"
                        loading={addingPasskey}
                        onclick={startAddPasskey}>
                        Add a passkey
                    </Button>
                {/snippet}
                {#if data.passkeys.length > 0}
                    <List label="Passkeys">
                        {#each data.passkeys as passkey (passkey.id)}
                            <ListRow
                                title={passkey.name}
                                meta={`Added ${formatDate(passkey.createdAt)} · ${passkey.lastUsedAt ? `Last used ${formatRelativeTime(passkey.lastUsedAt)}` : 'Not used yet'}`}>
                                {#snippet icon()}
                                    <KeyRound class="text-muted-foreground size-5" />
                                {/snippet}
                                {#snippet trailing()}
                                    <Button
                                        variant="outline"
                                        size="sm"
                                        class="cursor-pointer"
                                        disabled={!data.canManageFactors}
                                        onclick={() => {
                                            passkeyToRemove = passkey
                                            confirmRemovePasskey = true
                                        }}>
                                        Remove
                                    </Button>
                                {/snippet}
                            </ListRow>
                        {/each}
                    </List>
                {:else}
                    <p class="text-muted-foreground text-sm">No passkeys yet.</p>
                {/if}
            </Section>
        {/if}

        <Section
            title="Sessions"
            description="Browsers and apps signed in to your account. Sign out any you don't recognize.">
            {#snippet action()}
                {#if otherSessions.length > 0}
                    <Button
                        variant="outline"
                        size="sm"
                        class="cursor-pointer"
                        onclick={() => (confirmSignOutOthers = true)}>
                        Sign out other sessions
                    </Button>
                {/if}
            {/snippet}
            <List label="Sessions">
                {#each data.sessions as session (session.id)}
                    <ListRow title={session.device} meta={sessionMeta(session)}>
                        {#snippet icon()}
                            {#if isPhone(session.device)}
                                <Smartphone class="text-muted-foreground size-5" />
                            {:else}
                                <Monitor class="text-muted-foreground size-5" />
                            {/if}
                        {/snippet}
                        {#snippet status()}
                            {#if session.current}
                                <StatusBadge tone="info" label="This device" />
                            {/if}
                        {/snippet}
                        {#snippet trailing()}
                            {#if !session.current}
                                <Button
                                    variant="outline"
                                    size="sm"
                                    class="cursor-pointer"
                                    onclick={async () => {
                                        try {
                                            await runAction('revokeSession', { id: session.id })
                                        } catch (error) {
                                            toast.error((error as Error).message)
                                        }
                                    }}>
                                    Sign out
                                </Button>
                            {/if}
                        {/snippet}
                    </ListRow>
                {/each}
            </List>
        </Section>
    </div>
</PageContainer>

<Dialog.Root bind:open={totpOpen}>
    <Dialog.Content size="md">
        <Dialog.Header>
            <Dialog.Title>Set up an authenticator app</Dialog.Title>
            <Dialog.Description>
                Scan the code with your authenticator app, then enter the 6-digit code it shows.
            </Dialog.Description>
        </Dialog.Header>
        <form
            id="totp-form"
            method="POST"
            action="?/confirmTotp"
            class="space-y-4"
            use:enhance={() => {
                totpSaving = true
                totpError = null
                return async ({ result }) => {
                    totpSaving = false
                    if (result.type === 'success') {
                        totpOpen = false
                        toast.success('Two-step verification is on')
                        const codes = result.data?.recoveryCodes
                        if (Array.isArray(codes)) recoveryCodes = codes as string[]
                        await invalidateAll()
                    } else if (result.type === 'failure') {
                        const error = result.data?.error
                        totpError = typeof error === 'string' ? error : "That didn't work"
                    } else {
                        totpError = "That didn't work"
                    }
                }
            }}>
            {#if totpError}
                <InlineAlert tone="danger" title={totpError} />
            {/if}
            {#if totpSetup}
                <div class="flex justify-center">
                    <div class="size-44 rounded-md bg-white p-2" aria-label="QR code">
                        {@html totpSetup.qrSvg}
                    </div>
                </div>
                <Field
                    label="Can't scan it? Enter this key"
                    id="totp-secret"
                    help="Time-based, 6 digits, every 30 seconds.">
                    {#snippet children()}
                        <CopyField id="totp-secret" label="Setup key" value={totpSetup!.secret} />
                    {/snippet}
                </Field>
                <Field label="Code from the app" id="totp-code">
                    {#snippet children({ describedBy })}
                        <Input
                            id="totp-code"
                            name="code"
                            inputmode="numeric"
                            autocomplete="one-time-code"
                            placeholder="123456"
                            maxlength={7}
                            class="font-mono tracking-widest"
                            aria-describedby={describedBy}
                            bind:value={totpCode}
                            required />
                    {/snippet}
                </Field>
            {:else if !totpError}
                <p class="text-muted-foreground text-sm">Preparing...</p>
            {/if}
        </form>
        <Dialog.Footer>
            <Button variant="outline" class="cursor-pointer" onclick={() => (totpOpen = false)}>
                Cancel
            </Button>
            <Button
                type="submit"
                form="totp-form"
                class="cursor-pointer"
                disabled={!totpSetup}
                loading={totpSaving}>
                Turn on
            </Button>
        </Dialog.Footer>
    </Dialog.Content>
</Dialog.Root>

<Dialog.Root
    open={recoveryCodes !== null}
    onOpenChange={(open) => {
        if (!open) recoveryCodes = null
    }}>
    <Dialog.Content size="md">
        <Dialog.Header>
            <Dialog.Title>Save your recovery codes</Dialog.Title>
            <Dialog.Description>
                If you lose your phone and passkeys, each code signs you in once. This is the only
                time Omni shows them.
            </Dialog.Description>
        </Dialog.Header>
        {#if recoveryCodes}
            <ul
                class="bg-muted grid grid-cols-2 gap-x-6 gap-y-1 rounded-md p-4 font-mono text-sm"
                aria-label="Recovery codes">
                {#each recoveryCodes as code (code)}
                    <li>{code}</li>
                {/each}
            </ul>
        {/if}
        <Dialog.Footer>
            <Button
                variant="outline"
                class="cursor-pointer"
                onclick={async () => {
                    if (!recoveryCodes) return
                    await copyTextToClipboard(recoveryCodes.join('\n'))
                    toast.success('Copied')
                }}>
                Copy
            </Button>
            <Button
                variant="outline"
                class="cursor-pointer"
                onclick={() => recoveryCodes && downloadCodes(recoveryCodes)}>
                Download
            </Button>
            <Button class="cursor-pointer" onclick={() => (recoveryCodes = null)}>
                I've saved them
            </Button>
        </Dialog.Footer>
    </Dialog.Content>
</Dialog.Root>

<ConfirmDialog
    bind:open={confirmRemoveTotp}
    title="Remove the authenticator app?"
    description={data.passkeys.length > 0
        ? 'You can still use your passkeys as your second step.'
        : 'Two-step verification turns off and your recovery codes stop working.'}
    confirmLabel="Remove app"
    destructive
    errorTitle="Couldn't remove the app"
    onConfirm={() => runAction('disableTotp')} />

<ConfirmDialog
    bind:open={confirmNewCodes}
    title="Create new recovery codes?"
    description="Your current codes stop working."
    confirmLabel="Create codes"
    errorTitle="Couldn't create codes"
    onConfirm={regenerateCodes} />

<ConfirmDialog
    bind:open={confirmRemovePasskey}
    title={`Remove ${passkeyToRemove?.name ?? 'this passkey'}?`}
    description="You won't be able to sign in with it. You can add it again later."
    confirmLabel="Remove passkey"
    destructive
    errorTitle="Couldn't remove the passkey"
    onConfirm={() => runAction('deletePasskey', { id: passkeyToRemove!.id })} />

<ConfirmDialog
    bind:open={confirmSignOutOthers}
    title="Sign out other sessions?"
    description={`Every session except this one ends. That's ${otherSessions.length} ${otherSessions.length === 1 ? 'session' : 'sessions'}.`}
    confirmLabel="Sign out others"
    destructive
    errorTitle="Couldn't sign out the other sessions"
    onConfirm={() => runAction('revokeOtherSessions')} />

<Dialog.Root bind:open={passwordOpen}>
    <Dialog.Content size="md">
        <Dialog.Header>
            <Dialog.Title>Change password</Dialog.Title>
            <Dialog.Description>Use at least 8 characters.</Dialog.Description>
        </Dialog.Header>
        <form
            id="change-password-form"
            method="POST"
            action="/change-password"
            class="space-y-4"
            use:enhance={() => {
                passwordSaving = true
                passwordError = null
                return async ({ result }) => {
                    passwordSaving = false
                    if (result.type === 'success') {
                        passwordOpen = false
                        toast.success('Password changed')
                    } else if (result.type === 'failure') {
                        const error = result.data?.error
                        passwordError =
                            typeof error === 'string' ? error : "Couldn't change the password"
                    } else {
                        passwordError = "Couldn't change the password"
                    }
                }
            }}>
            {#if passwordError}
                <InlineAlert tone="danger" title={passwordError} />
            {/if}
            <Field label="Current password" id="currentPassword">
                {#snippet children({ describedBy })}
                    <Input
                        id="currentPassword"
                        name="currentPassword"
                        type="password"
                        autocomplete="current-password"
                        aria-describedby={describedBy}
                        required />
                {/snippet}
            </Field>
            <Field label="New password" id="newPassword">
                {#snippet children({ describedBy })}
                    <Input
                        id="newPassword"
                        name="newPassword"
                        type="password"
                        autocomplete="new-password"
                        aria-describedby={describedBy}
                        required />
                {/snippet}
            </Field>
            <Field label="Confirm new password" id="confirmPassword">
                {#snippet children({ describedBy })}
                    <Input
                        id="confirmPassword"
                        name="confirmPassword"
                        type="password"
                        autocomplete="new-password"
                        aria-describedby={describedBy}
                        required />
                {/snippet}
            </Field>
        </form>
        <Dialog.Footer>
            <Button variant="outline" class="cursor-pointer" onclick={() => (passwordOpen = false)}>
                Cancel
            </Button>
            <Button
                type="submit"
                form="change-password-form"
                class="cursor-pointer"
                loading={passwordSaving}>
                Change password
            </Button>
        </Dialog.Footer>
    </Dialog.Content>
</Dialog.Root>
