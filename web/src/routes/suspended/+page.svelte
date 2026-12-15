<script lang="ts">
    import { AuthShell } from '$lib/components/app'
    import { Button } from '$lib/components/ui/button/index.js'

    async function logout() {
        await fetch('/logout', { method: 'POST' })
        window.location.href = '/login'
    }
</script>

<svelte:head>
    <title>Account suspended - Omni</title>
</svelte:head>

<AuthShell title="Your account is suspended" description="Ask an admin to restore your access.">
    <Button variant="outline" size="lg" class="w-full" onclick={logout}>Sign out</Button>
</AuthShell>
