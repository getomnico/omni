<script lang="ts">
    import { enhance } from '$app/forms'
    import { Button } from '$lib/components/ui/button'
    import { Textarea } from '$lib/components/ui/textarea'
    import { Label } from '$lib/components/ui/label'
    import { Switch } from '$lib/components/ui/switch'
    import * as Card from '$lib/components/ui/card'
    import { Loader2 } from '@lucide/svelte'
    import { onMount } from 'svelte'
    import { beforeNavigate } from '$app/navigation'
    import type { PageProps } from './$types'
    import githubLogo from '$lib/images/icons/github.svg'

    let { data, form }: PageProps = $props()

    let enabled = $state(data.source.isActive)
    let repos = $state(data.repos.join('\n'))
    let orgs = $state(data.orgs.join('\n'))
    let users = $state(data.users.join('\n'))

    let isSubmitting = $state(false)
    let hasUnsavedChanges = $state(false)
    let skipUnsavedCheck = $state(false)

    let beforeUnloadHandler: ((e: BeforeUnloadEvent) => void) | null = null

    let originalEnabled = data.source.isActive
    const originalRepos = repos
    const originalOrgs = orgs
    const originalUsers = users

    onMount(() => {
        beforeUnloadHandler = (e: BeforeUnloadEvent) => {
            if (hasUnsavedChanges && !skipUnsavedCheck) {
                e.preventDefault()
                e.returnValue = ''
            }
        }

        window.addEventListener('beforeunload', beforeUnloadHandler)

        return () => {
            if (beforeUnloadHandler) {
                window.removeEventListener('beforeunload', beforeUnloadHandler)
            }
        }
    })

    beforeNavigate(({ cancel }) => {
        if (hasUnsavedChanges && !skipUnsavedCheck) {
            const shouldLeave = confirm(
                'You have unsaved changes. Are you sure you want to leave this page?',
            )
            if (!shouldLeave) {
                cancel()
            }
        }
    })

    $effect(() => {
        hasUnsavedChanges =
            enabled !== originalEnabled ||
            repos !== originalRepos ||
            orgs !== originalOrgs ||
            users !== originalUsers
    })
</script>

<svelte:head>
    <title>Configure GitHub - {data.source.name}</title>
</svelte:head>
<form
    method="POST"
    use:enhance={() => {
        isSubmitting = true
        return async ({ result, update }) => {
            if (result.type === 'redirect') {
                skipUnsavedCheck = true
                hasUnsavedChanges = false

                if (beforeUnloadHandler) {
                    window.removeEventListener('beforeunload', beforeUnloadHandler)
                    beforeUnloadHandler = null
                }
            }

            await update()
            isSubmitting = false
        }
    }}>
    <Card.Root class="relative">
        <Card.Header>
            <div class="flex items-start justify-between">
                <div>
                    <Card.Title class="flex items-center gap-2">
                        <img src={githubLogo} alt="GitHub" class="h-5 w-5" />
                        {data.source.name}
                    </Card.Title>
                    <Card.Description class="mt-1">
                        Index repositories, issues, PRs, and discussions from GitHub
                    </Card.Description>
                </div>
                <div class="flex items-center gap-2">
                    <Label for="enabled" class="text-sm">Enabled</Label>
                    <Switch
                        id="enabled"
                        bind:checked={enabled}
                        name="enabled"
                        class="cursor-pointer" />
                </div>
            </div>
        </Card.Header>

        <Card.Content>
            <p class="text-muted-foreground text-sm">
                Leave all three lists empty to index every repository the connected account can
                reach. Otherwise only the repositories below are indexed, and chat can only read or
                change those. One entry per line.
            </p>
            {#if form?.error}
                <p class="text-destructive mt-2 text-sm">{form.error}</p>
            {/if}
            <div class="mt-4 grid gap-4 sm:grid-cols-3">
                <div class="space-y-2">
                    <Label for="repos">Repositories</Label>
                    <Textarea id="repos" name="repos" bind:value={repos} placeholder="owner/name" />
                </div>
                <div class="space-y-2">
                    <Label for="orgs">Organizations</Label>
                    <Textarea id="orgs" name="orgs" bind:value={orgs} placeholder="my-org" />
                </div>
                <div class="space-y-2">
                    <Label for="users">Users</Label>
                    <Textarea id="users" name="users" bind:value={users} placeholder="octocat" />
                </div>
            </div>
        </Card.Content>
        <Card.Footer class="flex justify-end">
            <Button
                type="submit"
                disabled={isSubmitting || !hasUnsavedChanges}
                class="cursor-pointer">
                {#if isSubmitting}
                    <Loader2 class="mr-2 h-4 w-4 animate-spin" />
                {/if}
                Save Configuration
            </Button>
        </Card.Footer>
    </Card.Root>
</form>
