<script lang="ts">
    import { ConnectorSheet, Field, Section } from '$lib/components/app'
    import imapLogo from '$lib/images/icons/imap.svg'
    import { Input } from '$lib/components/ui/input'
    import { AuthType, ServiceProvider, SourceType } from '$lib/types'
    import { toast } from 'svelte-sonner'

    interface Props {
        open: boolean
        onSuccess?: () => void
        onCancel?: () => void
    }

    let { open = false, onSuccess, onCancel }: Props = $props()

    // Required connection fields
    let sourceName = $state('IMAP Mail')
    let host = $state('')
    let port = $state(993)
    let username = $state('')
    let password = $state('')

    // Optional filters
    let folderAllowlistRaw = $state('')
    let folderDenylistRaw = $state(
        'Trash, Spam, Junk, Junk Email, Deleted Items, Deleted Messages, [Gmail]/Trash, [Gmail]/Spam',
    )
    let maxMessageSizeMb = $state(0)

    let isSubmitting = $state(false)

    function parseCommaSeparated(value: string): string[] {
        return value
            .split(',')
            .map((s) => s.trim())
            .filter((s) => s.length > 0)
    }

    async function handleSubmit() {
        if (!host.trim()) {
            toast.error('IMAP server host is required')
            return
        }
        if (!username.trim()) {
            toast.error('Username is required')
            return
        }
        if (!password) {
            toast.error('Password is required')
            return
        }
        if (port < 1 || port > 65535) {
            toast.error('Port must be between 1 and 65535')
            return
        }

        isSubmitting = true

        try {
            const config = {
                display_name: sourceName.trim() || undefined,
                host: host.trim(),
                port: Number(port),
                encryption: 'tls',
                folder_allowlist: parseCommaSeparated(folderAllowlistRaw),
                folder_denylist: parseCommaSeparated(folderDenylistRaw),
                max_message_size: maxMessageSizeMb > 0 ? maxMessageSizeMb * 1024 * 1024 : 0,
                sync_enabled: true,
            }

            // 1. Create the source record
            const sourceResponse = await fetch('/api/sources', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    scope: 'org',
                    name: sourceName.trim() || 'IMAP Mail',
                    sourceType: SourceType.IMAP,
                    config,
                }),
            })

            if (!sourceResponse.ok) {
                const text = await sourceResponse.text()
                throw new Error(`Failed to create IMAP source: ${text}`)
            }

            const source = await sourceResponse.json()

            // 2. Persist credentials (username + password) via the encrypted
            //    service-credentials API.  The connector reads these on every sync
            //    via sdk_client.get_credentials(source_id).
            const credentialsResponse = await fetch('/api/service-credentials', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    sourceId: source.id,
                    provider: ServiceProvider.IMAP,
                    authType: AuthType.BASIC_AUTH,
                    principalEmail: username.trim(),
                    credentials: {
                        username: username.trim(),
                        password,
                    },
                }),
            })

            if (!credentialsResponse.ok) {
                const text = await credentialsResponse.text()
                throw new Error(`Failed to save IMAP credentials: ${text}`)
            }

            // A check that can't run keeps the source, which is already saved. The first
            // sync reports the problem.
            let rejection: string | null = null
            try {
                const checkResponse = await fetch(`/api/sources/${source.id}/action`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ action: 'validate_credentials', params: {} }),
                })
                if (checkResponse.ok) {
                    const { result } = await checkResponse.json()
                    if (result?.authenticated === false) {
                        rejection =
                            result.reason === 'login'
                                ? 'The server did not accept this username or password.'
                                : 'Omni could not connect. Check the server and port.'
                    }
                }
            } catch (error) {
                console.warn('Could not check the IMAP login:', error)
            }
            if (rejection) {
                await fetch(`/api/sources/${source.id}`, { method: 'DELETE' })
                throw new Error(rejection)
            }

            toast.success('IMAP added')
            resetForm()

            if (onSuccess) {
                onSuccess()
            }
        } catch (err: any) {
            console.error('Error setting up IMAP:', err)
            toast.error(err.message || 'Failed to connect IMAP account')
        } finally {
            isSubmitting = false
        }
    }

    function resetForm() {
        sourceName = 'IMAP Mail'
        host = ''
        port = 993
        username = ''
        password = ''
        folderAllowlistRaw = ''
        folderDenylistRaw =
            'Trash, Spam, Junk, Junk Email, Deleted Items, Deleted Messages, [Gmail]/Trash, [Gmail]/Spam'
        maxMessageSizeMb = 0
    }

    function handleCancel() {
        resetForm()
        if (onCancel) {
            onCancel()
        }
    }
</script>

<ConnectorSheet
    {open}
    guide="imap"
    title="Add IMAP mailbox"
    logo={imapLogo}
    description="Sync email from an IMAP mailbox, for example Gmail or Fastmail. Outlook.com and Microsoft 365 do not work. Omni encrypts your password."
    submitLabel="Add source"
    submitting={isSubmitting}
    onSubmit={handleSubmit}
    onCancel={handleCancel}>
    <Section title="1. Enter server details">
        <div class="space-y-4">
            <Field label="Account name" id="imap-name">
                {#snippet children({ describedBy })}
                    <Input
                        id="imap-name"
                        bind:value={sourceName}
                        placeholder="Work email"
                        aria-describedby={describedBy}
                        disabled={isSubmitting} />
                {/snippet}
            </Field>
            <Field label="IMAP server" id="imap-host">
                {#snippet children({ describedBy })}
                    <Input
                        id="imap-host"
                        bind:value={host}
                        placeholder="imap.example.com"
                        aria-describedby={describedBy}
                        disabled={isSubmitting}
                        required />
                {/snippet}
            </Field>
            <Field label="Port" id="imap-port" help="Usually 993. Omni does not support STARTTLS.">
                {#snippet children({ describedBy })}
                    <Input
                        id="imap-port"
                        type="number"
                        bind:value={port}
                        min={1}
                        max={65535}
                        aria-describedby={describedBy}
                        disabled={isSubmitting} />
                {/snippet}
            </Field>
        </div>
    </Section>
    <Section title="2. Paste credentials">
        <div class="space-y-4">
            <Field label="Username or email" id="imap-user">
                {#snippet children({ describedBy })}
                    <Input
                        id="imap-user"
                        bind:value={username}
                        placeholder="you@example.com"
                        autocomplete="username"
                        aria-describedby={describedBy}
                        disabled={isSubmitting}
                        required />
                {/snippet}
            </Field>
            <Field
                label="Password"
                id="imap-pass"
                help="With two-factor sign-in, use an app password.">
                {#snippet children({ describedBy })}
                    <Input
                        id="imap-pass"
                        type="password"
                        bind:value={password}
                        placeholder="Your IMAP password or app password"
                        autocomplete="current-password"
                        aria-describedby={describedBy}
                        disabled={isSubmitting}
                        required />
                {/snippet}
            </Field>
        </div>
    </Section>
    <Section title="3. Choose folders (optional)">
        <div class="space-y-4">
            <Field
                label="Only sync these folders"
                id="imap-allowlist"
                optional
                help="Comma-separated. Leave blank for all folders.">
                {#snippet children({ describedBy })}
                    <Input
                        id="imap-allowlist"
                        bind:value={folderAllowlistRaw}
                        placeholder="INBOX, Work, Archive"
                        aria-describedby={describedBy}
                        disabled={isSubmitting} />
                {/snippet}
            </Field>
            <Field
                label="Never sync these folders"
                id="imap-denylist"
                optional
                help="Comma-separated.">
                {#snippet children({ describedBy })}
                    <Input
                        id="imap-denylist"
                        bind:value={folderDenylistRaw}
                        placeholder="Spam, Trash, Junk"
                        aria-describedby={describedBy}
                        disabled={isSubmitting} />
                {/snippet}
            </Field>
            <Field
                label="Skip messages larger than (MB)"
                id="imap-maxsize"
                optional
                help="0 means no limit.">
                {#snippet children({ describedBy })}
                    <Input
                        id="imap-maxsize"
                        type="number"
                        bind:value={maxMessageSizeMb}
                        min={0}
                        aria-describedby={describedBy}
                        disabled={isSubmitting} />
                {/snippet}
            </Field>
        </div>
    </Section>
</ConnectorSheet>
