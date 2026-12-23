<script lang="ts">
    import { FileText, Mail, X } from '@lucide/svelte'
    import { InlineAlert, ProseSkeleton } from '$lib/components/app'
    import { Button } from '$lib/components/ui/button'
    import * as Tooltip from '$lib/components/ui/tooltip/index.js'
    import { documentPreviewSchema, type DocumentPreview } from '$lib/types/document-preview'
    import type { UserConfiguration } from '$lib/types/configuration'
    import type { SourceType } from '$lib/types'
    import type { NormalizedCitation } from '$lib/utils/citations'
    import { formatDateTime } from '$lib/utils/datetime'
    import { getSourceDisplayName } from '$lib/utils/icons'

    type Props = {
        citation: NormalizedCitation
        userConfiguration?: UserConfiguration | null
        onClose: () => void
    }

    type LoadState =
        | { kind: 'loading' }
        | { kind: 'loaded'; preview: DocumentPreview }
        | { kind: 'failed'; message: string }
        // The citation could not be traced to an indexed document.
        | { kind: 'unresolved' }

    let { citation, userConfiguration = null, onClose }: Props = $props()

    let documentId = $derived(citation.documentId)
    let attempt = $state(0)
    let loadState = $state<LoadState>({ kind: 'loading' })

    async function loadPreview(id: string, signal: AbortSignal): Promise<LoadState> {
        const response = await fetch(`/api/documents/${encodeURIComponent(id)}`, { signal })
        if (response.status === 404) {
            return { kind: 'failed', message: 'The stored copy of this source was not found.' }
        }
        if (!response.ok) {
            return { kind: 'failed', message: `The server answered with HTTP ${response.status}.` }
        }
        const parsed = documentPreviewSchema.safeParse(await response.json())
        if (!parsed.success) return { kind: 'failed', message: parsed.error.message }
        return { kind: 'loaded', preview: parsed.data }
    }

    $effect(() => {
        void attempt
        const id = documentId
        if (!id) {
            loadState = { kind: 'unresolved' }
            return
        }

        const controller = new AbortController()
        loadState = { kind: 'loading' }
        loadPreview(id, controller.signal)
            .then((state) => {
                if (!controller.signal.aborted) loadState = state
            })
            .catch((error: unknown) => {
                if (controller.signal.aborted) return
                loadState = {
                    kind: 'failed',
                    message: error instanceof Error ? error.message : String(error),
                }
            })

        return () => controller.abort()
    })

    let preview = $derived(loadState.kind === 'loaded' ? loadState.preview : null)
    let email = $derived(preview?.email ?? null)
    let isEmail = $derived(citation.isEmail || email !== null)
    // Citations of read_document results carry no source type, so prefer the stored one.
    let sourceName = $derived(
        (preview?.sourceType && getSourceDisplayName(preview.sourceType as SourceType)) ||
            citation.sourceName,
    )
    let title = $derived(preview?.title ?? citation.title)
</script>

{#snippet headerField(label: string, value: string)}
    <dt class="text-muted-foreground font-medium">{label}</dt>
    <dd class="min-w-0 break-words">{value}</dd>
{/snippet}

<aside
    aria-label={`Source preview: ${title}`}
    class="bg-background flex h-full min-w-0 flex-col overflow-hidden">
    <header class="flex h-14 shrink-0 items-center gap-2.5 border-b px-4">
        <div class="bg-muted/60 flex size-8 shrink-0 items-center justify-center rounded-md">
            {#if isEmail}
                <Mail class="size-4" />
            {:else}
                <FileText class="size-4" />
            {/if}
        </div>
        <div class="min-w-0 flex-1">
            <h2 class="text-foreground truncate text-sm font-medium">{title}</h2>
            <p class="text-muted-foreground truncate text-xs">
                {isEmail ? `Email · ${sourceName}` : sourceName}
            </p>
        </div>
        <Tooltip.Root>
            <Tooltip.Trigger>
                {#snippet child({ props })}
                    <Button
                        {...props}
                        variant="ghost"
                        size="icon-sm"
                        class="text-muted-foreground cursor-pointer"
                        aria-label="Close preview"
                        onclick={onClose}>
                        <X class="size-4" />
                    </Button>
                {/snippet}
            </Tooltip.Trigger>
            <Tooltip.Content>Close preview</Tooltip.Content>
        </Tooltip.Root>
    </header>
    <div class="min-h-0 flex-1 overflow-y-auto p-4 sm:p-6">
        {#if loadState.kind === 'loading'}
            <ProseSkeleton />
        {:else if preview}
            <div class="flex flex-col gap-4">
                {#if email}
                    <dl class="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs">
                        {@render headerField('From', email.from)}
                        {#if email.to.length > 0}
                            {@render headerField('To', email.to.join(', '))}
                        {/if}
                        {#if email.cc.length > 0}
                            {@render headerField('Cc', email.cc.join(', '))}
                        {/if}
                        {#if preview.date}
                            {@render headerField(
                                'Date',
                                formatDateTime(preview.date, userConfiguration),
                            )}
                        {/if}
                        {#if email.messageCount !== null && email.messageCount > 1}
                            {@render headerField('Messages', String(email.messageCount))}
                        {/if}
                    </dl>
                {:else if preview.date}
                    <p class="text-muted-foreground text-xs">
                        {formatDateTime(preview.date, userConfiguration)}
                    </p>
                {/if}
                <div
                    data-testid="citation-preview-content"
                    class="text-foreground text-sm break-words whitespace-pre-wrap">
                    {preview.content}
                </div>
                {#if preview.isTruncated}
                    <p class="text-muted-foreground text-xs">
                        Only the beginning of this document is shown.
                    </p>
                {/if}
            </div>
        {:else}
            <div class="flex flex-col gap-4">
                {#if loadState.kind === 'failed'}
                    <InlineAlert
                        tone="danger"
                        title="Couldn't load this preview"
                        description="The cited excerpt is shown instead."
                        details={loadState.message}>
                        {#snippet action()}
                            <Button variant="outline" size="sm" onclick={() => attempt++}>
                                Retry
                            </Button>
                        {/snippet}
                    </InlineAlert>
                {/if}
                <div class="flex flex-col gap-1">
                    <p class="text-muted-foreground text-xs font-medium">Cited excerpt</p>
                    <div class="text-foreground text-sm break-words whitespace-pre-wrap">
                        {citation.citedText}
                    </div>
                </div>
            </div>
        {/if}
    </div>
</aside>
