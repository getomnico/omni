<script lang="ts">
    import { ConnectorSheet, Field, Section } from '$lib/components/app'
    import nextcloudLogo from '$lib/images/icons/nextcloud.svg'
    import { Input } from '$lib/components/ui/input'
    import { AuthType, ServiceProvider, SourceType } from '$lib/types'
    import { toast } from 'svelte-sonner'

    interface Props {
        open: boolean
        onSuccess?: () => void
        onCancel?: () => void
    }

    let { open = false, onSuccess, onCancel }: Props = $props()

    let sourceName = $state('Nextcloud Files')
    let serverUrl = $state('')
    let username = $state('')
    let password = $state('')
    let basePath = $state('/')

    // Optional filters
    let extensionAllowlistRaw = $state('')
    let extensionDenylistRaw = $state('')
    let maxFileSizeMb = $state(0)

    let isSubmitting = $state(false)

    function parseCommaSeparated(value: string): string[] {
        return value
            .split(',')
            .map((s) => s.trim())
            .filter((s) => s.length > 0)
    }

    async function handleSubmit() {
        if (!serverUrl.trim()) {
            toast.error('Nextcloud server URL is required')
            return
        }
        if (!username.trim()) {
            toast.error('Username is required')
            return
        }
        if (!password) {
            toast.error('Password or app password is required')
            return
        }

        isSubmitting = true

        try {
            const config = {
                server_url: serverUrl.trim().replace(/\/+$/, ''),
                base_path: basePath.trim() || '/',
                extension_allowlist: parseCommaSeparated(extensionAllowlistRaw),
                extension_denylist: parseCommaSeparated(extensionDenylistRaw),
                max_file_size: maxFileSizeMb > 0 ? maxFileSizeMb * 1024 * 1024 : 0,
                sync_enabled: true,
            }

            // 1. Create the source record
            const sourceResponse = await fetch('/api/sources', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    scope: 'org',
                    name: sourceName.trim() || 'Nextcloud Files',
                    sourceType: SourceType.NEXTCLOUD,
                    config,
                }),
            })

            if (!sourceResponse.ok) {
                const text = await sourceResponse.text()
                throw new Error(`Failed to create Nextcloud source: ${text}`)
            }

            const source = await sourceResponse.json()

            // 2. Persist credentials (username + password) via the encrypted
            //    service-credentials API.
            const credentialsResponse = await fetch('/api/service-credentials', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    sourceId: source.id,
                    provider: ServiceProvider.NEXTCLOUD,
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
                throw new Error(`Failed to save Nextcloud credentials: ${text}`)
            }

            // Validate credentials against the Nextcloud server before declaring success.
            // If validation fails, delete the source and report the error.
            try {
                const validateResponse = await fetch(`/api/sources/${source.id}/action`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        action: 'validate_credentials',
                        params: config,
                    }),
                })
                if (validateResponse.ok) {
                    const result = await validateResponse.json()
                    if (result?.result?.authenticated === false) {
                        // Clean up the source we just created
                        await fetch(`/api/sources/${source.id}`, { method: 'DELETE' })
                        throw new Error(
                            'Authentication failed. Please check your username and password.',
                        )
                    }
                }
                // If the validate call itself fails (e.g. connector not yet registered),
                // continue — the user will find out on the first sync.
            } catch (validateErr: any) {
                if (validateErr.message.includes('Authentication failed')) {
                    throw validateErr
                }
                console.warn('Credential validation skipped:', validateErr.message)
            }

            toast.success('Nextcloud added')
            resetForm()

            if (onSuccess) {
                onSuccess()
            }
        } catch (err: any) {
            console.error('Error setting up Nextcloud:', err)
            toast.error(err.message || 'Failed to connect Nextcloud')
        } finally {
            isSubmitting = false
        }
    }

    function resetForm() {
        sourceName = 'Nextcloud Files'
        serverUrl = ''
        username = ''
        password = ''
        basePath = '/'
        extensionAllowlistRaw = ''
        extensionDenylistRaw = ''
        maxFileSizeMb = 0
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
    title="Add Nextcloud"
    logo={nextcloudLogo}
    description="Indexes files from your Nextcloud instance over WebDAV, read-only. Credentials are stored encrypted."
    submitLabel="Add source"
    submitting={isSubmitting}
    onSubmit={handleSubmit}
    onCancel={handleCancel}>
    <Section title="1. Connect your server">
        <div class="space-y-4">
            <Field label="Connection name" id="nc-name">
                {#snippet children({ describedBy, invalid })}
                    <Input
                        id="nc-name"
                        bind:value={sourceName}
                        placeholder="e.g. Company Nextcloud"
                        disabled={isSubmitting}
                        aria-describedby={describedBy}
                        aria-invalid={invalid} />
                {/snippet}
            </Field>
            <Field
                label="Server URL"
                id="nc-url"
                help="The base URL of your Nextcloud instance, without /remote.php.">
                {#snippet children({ describedBy, invalid })}
                    <Input
                        id="nc-url"
                        bind:value={serverUrl}
                        placeholder="https://cloud.example.com"
                        disabled={isSubmitting}
                        aria-describedby={describedBy}
                        aria-invalid={invalid}
                        required />
                {/snippet}
            </Field>
        </div>
    </Section>
    <Section title="2. Paste credentials">
        <div class="space-y-4">
            <div class="text-muted-foreground space-y-2 text-sm">
                <p>
                    Use a separate account for Omni. Omni only reads files, but Nextcloud has no
                    read-only password.
                </p>
                <p>
                    People find a file in Omni if it's shared with them in Nextcloud under the same
                    email address. Share the folders to index with this account and let it reshare
                    them, or only their owner and this account will find the files. To include group
                    shares, also make the account an admin of those groups.
                </p>
            </div>
            <Field label="Username" id="nc-user">
                {#snippet children({ describedBy, invalid })}
                    <Input
                        id="nc-user"
                        bind:value={username}
                        placeholder="your-username"
                        autocomplete="username"
                        disabled={isSubmitting}
                        aria-describedby={describedBy}
                        aria-invalid={invalid}
                        required />
                {/snippet}
            </Field>
            <Field
                label="Password"
                id="nc-pass"
                help="If two-factor authentication is on, create an app password in your Nextcloud security settings.">
                {#snippet children({ describedBy, invalid })}
                    <Input
                        id="nc-pass"
                        type="password"
                        bind:value={password}
                        placeholder="Your password or app password"
                        autocomplete="current-password"
                        disabled={isSubmitting}
                        aria-describedby={describedBy}
                        aria-invalid={invalid}
                        required />
                {/snippet}
            </Field>
            <details class="space-y-4">
                <summary
                    class="text-muted-foreground hover:text-foreground cursor-pointer text-sm select-none">
                    Advanced options
                </summary>
                <div class="space-y-4 pt-4">
                    <Field
                        label="Base path"
                        id="nc-basepath"
                        help="Only sync files under this path, such as /Documents. Use / for everything.">
                        {#snippet children({ describedBy, invalid })}
                            <Input
                                id="nc-basepath"
                                bind:value={basePath}
                                placeholder="/"
                                disabled={isSubmitting}
                                aria-describedby={describedBy}
                                aria-invalid={invalid} />
                        {/snippet}
                    </Field>
                    <Field
                        label="Only sync these file extensions"
                        id="nc-allowlist"
                        optional
                        help="Comma-separated. Leave blank for all.">
                        {#snippet children({ describedBy, invalid })}
                            <Input
                                id="nc-allowlist"
                                bind:value={extensionAllowlistRaw}
                                placeholder="pdf, docx, md"
                                disabled={isSubmitting}
                                aria-describedby={describedBy}
                                aria-invalid={invalid} />
                        {/snippet}
                    </Field>
                    <Field
                        label="Never sync these file extensions"
                        id="nc-denylist"
                        optional
                        help="Comma-separated.">
                        {#snippet children({ describedBy, invalid })}
                            <Input
                                id="nc-denylist"
                                bind:value={extensionDenylistRaw}
                                placeholder="tmp, log, bak"
                                disabled={isSubmitting}
                                aria-describedby={describedBy}
                                aria-invalid={invalid} />
                        {/snippet}
                    </Field>
                    <Field
                        label="Skip files larger than (MB)"
                        id="nc-maxsize"
                        optional
                        help="0 means no limit.">
                        {#snippet children({ describedBy, invalid })}
                            <Input
                                id="nc-maxsize"
                                type="number"
                                bind:value={maxFileSizeMb}
                                min={0}
                                disabled={isSubmitting}
                                aria-describedby={describedBy}
                                aria-invalid={invalid} />
                        {/snippet}
                    </Field>
                </div>
            </details>
        </div>
    </Section>
</ConnectorSheet>
