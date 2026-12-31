<script lang="ts">
    import { resolve } from '$app/paths'
    import { Button } from '$lib/components/ui/button'
    import type { UpdateNotice } from '$lib/types/update-notice'
    import { X } from '@lucide/svelte'
    import { toast } from 'svelte-sonner'

    const UPGRADE_GUIDE_URL = 'https://docs.getomni.co/admin/upgrades'

    let { notice }: { notice: Promise<UpdateNotice | null> } = $props()

    let current = $state<UpdateNotice | null>(null)
    let dismissedVersion = $state<string | null>(null)

    $effect(() => {
        notice.then((value) => (current = value))
    })

    async function dismiss(version: string) {
        dismissedVersion = version
        const response = await fetch(resolve('/api/update-notice'), {
            method: 'DELETE',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ version }),
        }).catch(() => null)

        if (!response?.ok) {
            dismissedVersion = null
            toast.error("Couldn't dismiss the update notice")
        }
    }
</script>

{#if current && current.latestVersion !== dismissedVersion}
    {@const version = current.latestVersion}
    <section aria-label="Update available" class="border-border bg-card rounded-lg border p-3">
        <div class="flex items-start justify-between gap-2">
            <h2 class="text-sm font-medium">Omni {version} is available</h2>
            <Button
                variant="ghost"
                size="icon-sm"
                class="text-muted-foreground -mt-1.5 -mr-1.5 cursor-pointer"
                aria-label="Dismiss until the next version"
                title="Dismiss until the next version"
                onclick={() => dismiss(version)}>
                <X class="size-4" />
            </Button>
        </div>
        <p class="text-muted-foreground text-xs">This server runs {current.currentVersion}.</p>
        <div class="mt-2 flex gap-4 text-xs font-medium">
            <a
                href={UPGRADE_GUIDE_URL}
                target="_blank"
                rel="noopener noreferrer"
                class="underline underline-offset-4">How to upgrade</a>
            <a
                href={current.releaseNotesUrl}
                target="_blank"
                rel="noopener noreferrer"
                class="text-muted-foreground hover:text-foreground underline underline-offset-4">
                Release notes
            </a>
        </div>
    </section>
{/if}
