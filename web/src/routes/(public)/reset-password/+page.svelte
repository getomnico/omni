<script lang="ts">
    import { enhance } from '$app/forms'
    import { AuthShell, Field, InlineAlert } from '$lib/components/app'
    import { Button } from '$lib/components/ui/button/index.js'
    import { Input } from '$lib/components/ui/input/index.js'
    import type { PageProps } from './$types'

    const { data, form }: PageProps = $props()

    let loading = $state(false)
</script>

<svelte:head>
    <title>Choose a new password - Omni</title>
    <meta name="referrer" content="no-referrer" />
</svelte:head>

{#if data.token}
    <AuthShell
        title="Choose a new password"
        description="Use at least 8 characters. You'll be signed out on every device.">
        {#snippet notice()}
            {#if form?.error}
                <InlineAlert tone="danger" title={form.error} />
            {/if}
        {/snippet}

        <form
            method="POST"
            class="space-y-4"
            use:enhance={() => {
                loading = true
                return async ({ result, update }) => {
                    if (result.type !== 'redirect') loading = false
                    await update()
                }
            }}>
            <input type="hidden" name="token" value={data.token} />
            <Field label="New password" id="password">
                {#snippet children({ describedBy, invalid })}
                    <Input
                        id="password"
                        name="password"
                        type="password"
                        autocomplete="new-password"
                        class="h-10"
                        minlength={8}
                        aria-describedby={describedBy}
                        aria-invalid={invalid}
                        required
                        disabled={loading} />
                {/snippet}
            </Field>
            <Field label="Confirm new password" id="confirmPassword">
                {#snippet children({ describedBy, invalid })}
                    <Input
                        id="confirmPassword"
                        name="confirmPassword"
                        type="password"
                        autocomplete="new-password"
                        class="h-10"
                        minlength={8}
                        aria-describedby={describedBy}
                        aria-invalid={invalid}
                        required
                        disabled={loading} />
                {/snippet}
            </Field>
            <Button type="submit" size="lg" class="w-full cursor-pointer" disabled={loading}>
                {loading ? 'Saving...' : 'Set new password'}
            </Button>
        </form>
    </AuthShell>
{:else}
    <AuthShell
        title="This link has expired"
        description="Reset links work once and expire after 30 minutes. Ask for a new one.">
        {#snippet footer()}
            <a href="/forgot-password" class="text-link hover:underline">Send a new link</a>
        {/snippet}
    </AuthShell>
{/if}
