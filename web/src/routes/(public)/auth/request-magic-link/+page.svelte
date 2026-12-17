<script lang="ts">
    import { enhance } from '$app/forms'
    import { AuthShell, Field, InlineAlert } from '$lib/components/app'
    import { Button } from '$lib/components/ui/button/index.js'
    import { Input } from '$lib/components/ui/input/index.js'
    import type { PageProps } from './$types'

    const { form }: PageProps = $props()

    let loading = $state(false)
</script>

<svelte:head>
    <title>Sign in with email - Omni</title>
</svelte:head>

<AuthShell title="Sign in with email" description="Omni emails you a link that signs you in.">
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
            return async ({ update }) => {
                await update()
                loading = false
            }
        }}>
        <Field label="Email" id="email">
            {#snippet children({ describedBy, invalid })}
                <Input
                    id="email"
                    name="email"
                    type="email"
                    autocomplete="email"
                    placeholder="you@company.com"
                    class="h-10"
                    value={form?.email ?? ''}
                    aria-describedby={describedBy}
                    aria-invalid={invalid}
                    required
                    disabled={loading} />
            {/snippet}
        </Field>
        <Button type="submit" size="lg" class="w-full" disabled={loading}>
            {loading ? 'Sending...' : 'Email me a link'}
        </Button>
    </form>

    {#snippet footer()}
        <a href="/login" class="text-link hover:underline">Use a password instead</a>
    {/snippet}
</AuthShell>
