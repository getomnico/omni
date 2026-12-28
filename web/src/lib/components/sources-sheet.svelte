<script lang="ts">
    import { safeHref } from '$lib/markdown/marked'
    import { FileText, Globe, Library, Mail } from '@lucide/svelte'
    import * as Sheet from '$lib/components/ui/sheet'
    import { Button } from '$lib/components/ui/button'
    import { List, ListRow } from '$lib/components/app'
    import SourceLogo from '$lib/components/app/source-logo.svelte'
    import type { UserConfiguration } from '$lib/types/configuration'
    import { opensStoredPreview, type NormalizedCitation } from '$lib/utils/citations'
    import { formatDate } from '$lib/utils/datetime'

    type Props = {
        sources: NormalizedCitation[]
        userConfiguration?: UserConfiguration | null
        /** Called when a cited email, which has no link, is clicked. */
        onPreviewCitation?: (citation: NormalizedCitation) => void
    }

    let { sources, userConfiguration = null, onPreviewCitation }: Props = $props()

    function previewHandler(source: NormalizedCitation): (() => void) | undefined {
        if (!onPreviewCitation || !opensStoredPreview(source)) return undefined
        const preview = onPreviewCitation
        return () => {
            // The sheet is modal and would cover the pane the preview opens in.
            open = false
            preview(source)
        }
    }
    let open = $state(false)

    // IMAP sources are labelled "imap:{account} / {folder} / {YYYY-MM-DD} / {subject}".
    function imapLocation(source: NormalizedCitation): string[] {
        if (!source.iconHint?.startsWith('imap:')) return []
        const [account, folder] = source.iconHint.slice('imap:'.length).split(' / ')
        return [account, folder].filter((part): part is string => Boolean(part))
    }

    function metaLine(source: NormalizedCitation): string {
        const parts = [source.isEmail ? 'Email' : source.sourceName, ...imapLocation(source)]
        if (source.date) parts.push(formatDate(source.date, userConfiguration))
        return parts.join(' · ')
    }
</script>

<Sheet.Root bind:open>
    <Sheet.Trigger>
        {#snippet child({ props })}
            <Button {...props} variant="outline" size="sm" data-testid="sources-button">
                <Library />
                {sources.length === 1 ? '1 source' : `${sources.length} sources`}
            </Button>
        {/snippet}
    </Sheet.Trigger>
    <Sheet.Content>
        <Sheet.Header>
            <Sheet.Title>
                Sources
                <span class="text-muted-foreground text-sm font-normal">{sources.length}</span>
            </Sheet.Title>
            <Sheet.Description class="sr-only">Sources cited in this answer</Sheet.Description>
        </Sheet.Header>
        <Sheet.Body class="pt-0">
            <List label="Sources" class="border-t-0">
                {#each sources as source (source.sourceId)}
                    <ListRow
                        title={source.title}
                        meta={metaLine(source)}
                        href={safeHref(source.href)}
                        external
                        onclick={previewHandler(source)}>
                        {#snippet icon()}
                            {#if source.iconSrc}
                                <SourceLogo src={source.iconSrc} />
                            {:else if source.isEmail}
                                <Mail class="text-muted-foreground size-5" />
                            {:else if source.sourceName === 'Web'}
                                <Globe class="text-muted-foreground size-5" />
                            {:else}
                                <FileText class="text-muted-foreground size-5" />
                            {/if}
                        {/snippet}
                    </ListRow>
                {/each}
            </List>
        </Sheet.Body>
    </Sheet.Content>
</Sheet.Root>
