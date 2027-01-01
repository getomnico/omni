<script lang="ts">
    import { Button } from '$lib/components/ui/button'
    import * as DropdownMenu from '$lib/components/ui/dropdown-menu'
    import * as Popover from '$lib/components/ui/popover'
    import * as Select from '$lib/components/ui/select'
    import {
        ArrowRight,
        ArrowUp,
        Loader2,
        Square,
        Search,
        FileText,
        Paperclip,
        Plus,
    } from '@lucide/svelte'
    import { onDestroy, tick } from 'svelte'
    import { MediaQuery } from 'svelte/reactivity'
    import { cn } from '$lib/utils'
    import type { Component, Snippet } from 'svelte'
    import * as Tooltip from '$lib/components/ui/tooltip'
    import type { TypeaheadResult } from '$lib/types/search'
    import type { MentionedDocument } from '$lib/types/message'
    import { getDocumentIconPath } from '$lib/utils/icons'
    import { formatProviderName } from '$lib/utils/providers.js'
    import { hasMinimumQueryLength } from '$lib/utils/query'
    import { AUTO_MODEL_ID } from '$lib/model-selection'
    import { filesFromClipboardData, filesFromClipboardHtml } from '$lib/attachments/clipboard'

    interface PopoverItem {
        label: string
        icon?: Component
        iconPath?: string
        onClick: () => void
    }

    export interface ModelOption {
        id: string
        displayName: string
        providerType: string
        isDefault: boolean
        supportsVision?: boolean | null
        routing?: { routingTier: string | null } | null
    }

    interface UserInputProps {
        value: string
        inputMode: InputMode
        onSubmit: () => void | Promise<void>
        onInput: (value: string) => void
        placeholders?: Record<InputMode, string>
        isLoading?: boolean
        isStreaming?: boolean
        allowSubmitWhileStreaming?: boolean
        stopInProgress?: boolean
        onStop?: () => void
        disabled?: boolean
        popoverItems?: PopoverItem[]
        showPopover?: boolean
        onPopoverChange?: (open: boolean) => void
        maxWidth?: string
        containerClass?: string
        models?: ModelOption[]
        autoAvailable?: boolean
        selectedModelId?: string | null
        onModelChange?: (modelId: string) => void
        onAttachClick?: () => void
        onFilesDropped?: (files: FileList | File[]) => void
        /** Shown in a strip tucked behind the top edge of the box. */
        header?: Snippet
        attachments?: Snippet
        /** Controls for the bottom row, after the attach button. */
        toolbar?: Snippet
        /** More items for the + menu. Without them, + opens the file picker. */
        addMenuItems?: Snippet<[{ close: () => void }]>
        mentionedDocs?: MentionedDocument[]
        canSubmit?: boolean
        ariaLabel?: string
        /** Shows the chat's model as plain text where the picker would be, for chats whose model cannot change. */
        fixedModelLabel?: string | null
    }

    export type InputMode = 'search' | 'chat'
    const DEFAULT_PLACEHOLDERS: Record<InputMode, string> = {
        search: 'Search...',
        chat: 'Ask...',
    }

    let {
        value = $bindable(''),
        inputMode = $bindable(),
        onSubmit,
        onInput,
        placeholders = DEFAULT_PLACEHOLDERS,
        isLoading = false,
        isStreaming = false,
        allowSubmitWhileStreaming = false,
        stopInProgress = false,
        onStop,
        disabled = false,
        popoverItems = [],
        showPopover = false,
        onPopoverChange,
        maxWidth = 'max-w-4xl',
        containerClass = '',
        models = [],
        autoAvailable = false,
        selectedModelId = null,
        onModelChange,
        onAttachClick,
        onFilesDropped,
        attachments,
        addMenuItems,
        toolbar,
        header,
        mentionedDocs = $bindable([]),
        canSubmit = undefined,
        ariaLabel = undefined,
        fixedModelLabel = null,
    }: UserInputProps = $props()

    let addMenuOpen = $state(false)

    let isDragging = $state(false)

    let dragDepth = 0

    function isFileDrag(e: DragEvent): boolean {
        return !!e.dataTransfer?.types?.includes('Files')
    }

    // Search has nowhere to put attachments; swallow the drop so the browser
    // does not navigate to the file.
    function handleDragEnter(e: DragEvent) {
        if (!onFilesDropped || !isFileDrag(e)) return
        e.preventDefault()
        if (inputMode === 'search') return
        dragDepth++
        isDragging = true
    }

    function handleDragOver(e: DragEvent) {
        if (!onFilesDropped || !isFileDrag(e)) return
        e.preventDefault()
        if (e.dataTransfer) e.dataTransfer.dropEffect = inputMode === 'search' ? 'none' : 'copy'
    }

    function handleDragLeave(e: DragEvent) {
        if (!onFilesDropped || !isFileDrag(e)) return
        e.preventDefault()
        dragDepth = Math.max(0, dragDepth - 1)
        if (dragDepth === 0) isDragging = false
    }

    function handleDrop(e: DragEvent) {
        if (!onFilesDropped || !isFileDrag(e)) return
        e.preventDefault()
        dragDepth = 0
        isDragging = false
        if (inputMode === 'search') return
        if (e.dataTransfer?.files && e.dataTransfer.files.length > 0) {
            onFilesDropped(e.dataTransfer.files)
        }
    }

    function handlePaste(e: ClipboardEvent) {
        if (inputMode === 'search') {
            const text = e.clipboardData?.getData('text/plain')
            if (text) {
                e.preventDefault()
                document.execCommand('insertText', false, text.replace(/\s*\n\s*/g, ' '))
                return
            }
        }
        if (!onFilesDropped) return
        const files = filesFromClipboardData(e.clipboardData)
        if (inputMode === 'search') {
            if (files.length > 0) e.preventDefault()
            return
        }
        if (files.length > 0) {
            e.preventDefault()
            onFilesDropped(files)
            return
        }
        const html = e.clipboardData?.getData('text/html')
        if (html && /<img\b/i.test(html)) {
            // Web-image paste (Safari's default when copying an image on a
            // page): the browser never exposes it as a file, so materialize
            // it via the from-url proxy. Cancel the default insertion of a
            // raw <img> into the editable regardless of the fetch outcome.
            e.preventDefault()
            void filesFromClipboardHtml(html).then((resolved) => {
                if (resolved.length > 0) onFilesDropped?.(resolved)
            })
        }
    }

    let showModelSelector = $derived(models.length >= 2 && fixedModelLabel === null)

    let selectedModelName = $derived(
        selectedModelId === AUTO_MODEL_ID
            ? 'Auto'
            : models.find((m) => m.id === selectedModelId)?.displayName,
    )

    let groupedModels = $derived(
        Object.entries(
            models.reduce<Record<string, ModelOption[]>>((acc, m) => {
                if (!acc[m.providerType]) {
                    acc[m.providerType] = []
                }
                acc[m.providerType].push(m)
                return acc
            }, {}),
        ),
    )

    const coarsePointer = new MediaQuery('pointer: coarse')

    export function focus() {
        inputRef?.focus({ preventScroll: true })
    }

    export function focusAtEnd() {
        inputRef?.focus()
        placeCaretAtEnd()
    }

    let inputRef: HTMLDivElement
    let shellRef: HTMLDivElement | null = null
    // True while the shell height tween runs; the recent-searches popover waits for it.
    let morphing = $state(false)
    let morphFallback: ReturnType<typeof setTimeout> | undefined
    // Set when a multi-line chat draft is joined for search, so returning to chat
    // without editing brings the line breaks back.
    let joinedDraft: { original: string; joined: string } | null = null
    let draftEdited = false

    onDestroy(() => clearTimeout(morphFallback))
    let popoverContainer: HTMLDivElement | undefined = $state()
    let placeholder = $derived(placeholders[inputMode])

    let effectiveEligibility = $derived.by(() => {
        if (canSubmit !== undefined) return canSubmit
        return value.trim().length > 0 || mentionedDocs.length > 0
    })
    // While a response streams, Stop stays available; a typed follow-up adds Send next to it.
    let showStop = $derived(isStreaming)
    let showSend = $derived(!isStreaming || (allowSubmitWhileStreaming && effectiveEligibility))

    // @-mention state
    let mentionActive = $state(false)
    let mentionQuery = $state('')
    let mentionResults: TypeaheadResult[] = $state([])
    let mentionHighlightIndex = $state(0)
    let debounceTimer: ReturnType<typeof setTimeout> | undefined

    // Mention anchor: the text node and offset where `@` was found
    let mentionAnchorNode: Text | null = null
    let mentionAnchorOffset = 0

    let effectivePopoverItems: PopoverItem[] = $derived(
        inputMode === 'chat' && mentionActive && mentionResults.length > 0
            ? mentionResults.map((result) => ({
                  label: result.title,
                  icon: FileText,
                  iconPath:
                      getDocumentIconPath(result.source_type, result.content_type) ?? undefined,
                  onClick: () => insertMentionChip(result),
              }))
            : popoverItems,
    )

    let effectiveShowPopover = $derived.by(() => {
        if (inputMode === 'chat' && mentionActive) {
            return mentionResults.length > 0
        }
        return inputMode === 'search' && showPopover && !morphing
    })

    // Extract text content, stripping mention-chip text for chat mode.
    // In search mode, chip title text is included (existing behavior).
    function textWithoutMentionChips(): string {
        if (!inputRef) return ''
        if (inputMode === 'search') return inputRef.innerText
        return editorText(inputRef)
    }

    // The editor is plaintext-only, so typing and pasting leave text nodes with
    // "\n". Browsers without it write <br> and <div>/<p> lines instead, which
    // textContent would glue together without a line break.
    function editorText(root: Node): string {
        let text = ''
        const walk = (node: Node) => {
            for (const child of node.childNodes) {
                if (child.nodeType === Node.TEXT_NODE) {
                    text += child.textContent ?? ''
                } else if (child instanceof HTMLElement) {
                    if (child.dataset.documentId !== undefined) continue
                    if (child.tagName === 'BR') {
                        text += '\n'
                        continue
                    }
                    const isLine = child.tagName === 'DIV' || child.tagName === 'P'
                    if (isLine && text.length > 0 && !text.endsWith('\n')) text += '\n'
                    walk(child)
                }
            }
        }
        walk(root)
        return text
    }

    // Sync externally controlled value/mentionedDocs to the live DOM.
    // When the parent resets both to empty (successful submit), clear all
    // children including chips. When chips exist but values are nonempty,
    // leave DOM intact (parent is editing, not resetting).
    $effect(() => {
        if (!inputRef) return
        if (value === '' && mentionedDocs.length === 0) {
            // Controlled clear: parent reset after successful submit.
            inputRef.replaceChildren()
            return
        }
        const hasChips = inputRef.querySelector('[data-document-id]')
        // Compared with the text as the editor reads it: innerText renders line
        // breaks differently, and rewriting the DOM would throw the caret to the start.
        if (!hasChips && value !== textWithoutMentionChips()) {
            if (value) {
                inputRef.innerText = value
            } else {
                inputRef.replaceChildren()
            }
        }
    })

    function scanMentionedDocs() {
        if (inputMode !== 'chat' || !inputRef) {
            mentionedDocs = []
            return
        }
        const chips = inputRef.querySelectorAll('[data-document-id]')
        mentionedDocs = Array.from(chips).map((chip) => {
            const element = chip as HTMLElement
            return {
                document_id: element.dataset.documentId ?? '',
                title: element.dataset.title ?? element.textContent ?? '',
                source_type: element.dataset.sourceType,
                content_type: element.dataset.contentType,
            }
        })
    }

    function closeMention() {
        mentionActive = false
        mentionQuery = ''
        mentionResults = []
        mentionHighlightIndex = 0
        mentionAnchorNode = null
        mentionAnchorOffset = 0
        if (debounceTimer) {
            clearTimeout(debounceTimer)
            debounceTimer = undefined
        }
    }

    function detectMention() {
        if (inputMode !== 'chat') {
            closeMention()
            return
        }

        const sel = window.getSelection()
        if (!sel || sel.rangeCount === 0) {
            closeMention()
            return
        }

        const range = sel.getRangeAt(0)
        const node = range.startContainer
        if (node.nodeType !== Node.TEXT_NODE) {
            closeMention()
            return
        }

        const text = node.textContent || ''
        const cursorPos = range.startOffset

        // Scan backwards from cursor for `@`. Spaces are allowed in document
        // titles/queries (e.g. "@Asset Risk"), but mentions do not span lines.
        let atIndex = -1
        for (let i = cursorPos - 1; i >= 0; i--) {
            const ch = text[i]
            if (ch === '@') {
                // `@` must be at start of text or preceded by whitespace
                if (i === 0 || /\s/.test(text[i - 1])) {
                    atIndex = i
                }
                break
            }
            if (ch === '\n') break
        }

        if (atIndex === -1) {
            closeMention()
            return
        }

        const query = text.slice(atIndex + 1, cursorPos)
        mentionAnchorNode = node as Text
        mentionAnchorOffset = atIndex

        if (!hasMinimumQueryLength(query)) {
            if (debounceTimer) clearTimeout(debounceTimer)
            mentionActive = true
            mentionQuery = query
            mentionResults = []
            return
        }

        mentionActive = true
        mentionQuery = query
        mentionHighlightIndex = 0

        if (debounceTimer) clearTimeout(debounceTimer)
        debounceTimer = setTimeout(() => {
            fetchTypeahead(query)
        }, 150)
    }

    async function fetchTypeahead(query: string) {
        if (inputMode !== 'chat') return

        try {
            const res = await fetch(`/api/typeahead?q=${encodeURIComponent(query)}&limit=5`)
            if (!res.ok) {
                mentionResults = []
                return
            }
            const data = await res.json()
            if (inputMode === 'chat' && mentionActive && mentionQuery === query) {
                mentionResults = data.results || []
                mentionHighlightIndex = 0
            }
        } catch {
            mentionResults = []
        }
    }

    function insertMentionChip(result: TypeaheadResult) {
        if (inputMode !== 'chat' || !mentionAnchorNode || !inputRef) return

        const queryEndOffset = Math.min(
            mentionAnchorOffset + 1 + mentionQuery.length,
            mentionAnchorNode.textContent?.length ?? mentionAnchorOffset,
        )

        // Create a range from `@` to the end of the current mention query. Do
        // not rely on window selection here: mouse-selecting a suggestion can
        // move focus/selection from the composer to the popover button.
        const range = document.createRange()
        range.setStart(mentionAnchorNode, mentionAnchorOffset)
        range.setEnd(mentionAnchorNode, queryEndOffset)
        range.deleteContents()

        // Create the chip element
        const chip = document.createElement('span')
        chip.contentEditable = 'false'
        chip.dataset.documentId = result.document_id
        chip.dataset.title = result.title
        chip.dataset.sourceType = result.source_type
        chip.dataset.contentType = result.content_type
        chip.className =
            'bg-muted text-foreground inline-flex max-w-64 items-center gap-1.5 rounded-full border px-1.5 py-0.5 align-baseline text-sm select-none'

        const iconPath = getDocumentIconPath(result.source_type, result.content_type)
        if (iconPath) {
            const icon = document.createElement('img')
            icon.src = iconPath
            icon.alt = ''
            icon.className = 'h-3.5 w-3.5 shrink-0 object-contain'
            chip.append(icon)
        }

        const label = document.createElement('span')
        label.className = 'truncate'
        label.textContent = result.title
        chip.append(label)

        // Insert chip + trailing space
        range.insertNode(chip)

        const space = document.createTextNode('\u00A0')
        chip.after(space)

        closeMention()
        scanMentionedDocs()
        value = textWithoutMentionChips()
        onInput(value)

        // Closing the popover can update focus. Restore the caret after the
        // inserted chip once DOM/state updates have settled.
        requestAnimationFrame(() => {
            inputRef?.focus({ preventScroll: true })
            const sel = window.getSelection()
            if (!sel || !space.isConnected) return
            const newRange = document.createRange()
            newRange.setStart(space, space.length)
            newRange.collapse(true)
            sel.removeAllRanges()
            sel.addRange(newRange)
        })
    }

    function handleKeyPress(event: KeyboardEvent) {
        if (inputMode === 'chat' && mentionActive && mentionResults.length > 0) {
            if (event.key === 'ArrowDown') {
                event.preventDefault()
                mentionHighlightIndex = (mentionHighlightIndex + 1) % mentionResults.length
                return
            }
            if (event.key === 'ArrowUp') {
                event.preventDefault()
                mentionHighlightIndex =
                    (mentionHighlightIndex - 1 + mentionResults.length) % mentionResults.length
                return
            }
            if (event.key === 'Enter') {
                event.preventDefault()
                insertMentionChip(mentionResults[mentionHighlightIndex])
                return
            }
            if (event.key === 'Escape') {
                event.preventDefault()
                closeMention()
                return
            }
        }

        if (event.key === 'Enter' && inputMode === 'search' && event.shiftKey) {
            event.preventDefault()
            return
        }

        // On-screen keyboards have no Shift+Enter, so there Enter starts a new
        // line and the send button (or Ctrl/Cmd+Enter) sends. A search is one
        // line, so Enter runs it.
        if (
            event.key === 'Enter' &&
            inputMode === 'chat' &&
            coarsePointer.current &&
            !event.metaKey &&
            !event.ctrlKey
        ) {
            return
        }

        if (
            event.key === 'Enter' &&
            !event.shiftKey &&
            (!isStreaming || allowSubmitWhileStreaming)
        ) {
            event.preventDefault()
            handleSubmitClick()
        }
    }

    async function handleSubmitClick() {
        if (
            effectiveEligibility &&
            !disabled &&
            !isLoading &&
            (!isStreaming || allowSubmitWhileStreaming)
        ) {
            await onSubmit()
        }
    }

    function handleStopClick() {
        if (onStop) {
            onStop()
        }
    }

    function handleInputChange() {
        if (inputRef) {
            draftEdited = true
            value = textWithoutMentionChips()
            onInput(value)
            scanMentionedDocs()
            detectMention()
            if (!mentionActive && onPopoverChange) {
                onPopoverChange(false)
            }
        }
    }

    function handleFocus() {
        if (popoverItems.length > 0 && onPopoverChange) {
            onPopoverChange(true)
        }
    }

    function handleBlur() {
        // Delay to allow popover item clicks to register
        setTimeout(() => {
            if (!mentionActive && onPopoverChange) {
                onPopoverChange(false)
            }
        }, 150)
    }

    function handlePopoverItemClick(item: PopoverItem) {
        item.onClick()
        if (!mentionActive && onPopoverChange) {
            onPopoverChange(false)
        }
    }

    function placeCaretAtEnd() {
        const selection = window.getSelection()
        if (!selection) return
        const range = document.createRange()
        range.selectNodeContents(inputRef)
        range.collapse(false)
        selection.removeAllRanges()
        selection.addRange(range)
    }

    function syncValueFromDom() {
        value = textWithoutMentionChips()
        scanMentionedDocs()
        onInput(value)
    }

    function endMorph() {
        clearTimeout(morphFallback)
        if (!shellRef) return
        shellRef.style.transition = ''
        shellRef.style.height = ''
        shellRef.style.minHeight = ''
        morphing = false
        if (inputMode === 'search' && !value.trim() && document.activeElement === inputRef) {
            handleFocus()
        }
    }

    function focusEditorFromShell(event: MouseEvent) {
        const target = event.target as HTMLElement
        if (inputRef.contains(target) || target.closest('button, a, [role=combobox]')) return
        event.preventDefault()
        inputRef.focus()
    }

    function handleShellTransitionEnd(event: TransitionEvent) {
        if (morphing && event.target === shellRef && event.propertyName === 'height') endMorph()
    }

    export async function changeMode(newMode: InputMode, options: { focus: boolean }) {
        if (newMode === inputMode || !shellRef) return
        const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches
        const fromHeight = shellRef.offsetHeight

        let textOverride: string | null = null
        closeMention()
        onPopoverChange?.(false)
        inputMode = newMode

        if (newMode === 'search') {
            for (const chip of inputRef.querySelectorAll('[data-document-id]')) {
                chip.replaceWith(chip.textContent ?? '')
            }
            mentionedDocs = []
            const original = inputRef.innerText
            const joined = original.replace(/\s*\n\s*/g, ' ').trim()
            if (joined !== original) {
                joinedDraft = { original, joined }
                draftEdited = false
                textOverride = joined
            }
        } else if (joinedDraft) {
            if (!draftEdited) textOverride = joinedDraft.original
            joinedDraft = null
        }
        inputRef.scrollTop = 0
        inputRef.scrollLeft = 0
        if (textOverride === null) {
            syncValueFromDom()
        } else {
            // The value-to-DOM effect writes the text into the editor.
            value = textOverride
            scanMentionedDocs()
            onInput(value)
        }

        await tick()
        if (!shellRef || !inputRef) return

        if (options.focus) {
            inputRef.focus()
            placeCaretAtEnd()
        }

        // Drop any styles left by an interrupted tween before measuring the
        // target; without transitions off, offsetHeight would return a mid-tween value.
        shellRef.style.transition = 'none'
        shellRef.style.height = ''
        shellRef.style.minHeight = ''
        const toHeight = shellRef.offsetHeight
        if (reduceMotion || fromHeight === toHeight) {
            endMorph()
            return
        }
        morphing = true
        shellRef.style.minHeight = '0'
        shellRef.style.height = `${fromHeight}px`
        void shellRef.offsetHeight
        shellRef.style.transition = ''
        shellRef.style.height = `${toHeight}px`
        clearTimeout(morphFallback)
        morphFallback = setTimeout(endMorph, 400)
    }
</script>

<div
    class={cn('relative w-full', maxWidth, containerClass)}
    bind:this={popoverContainer}
    ondragenter={handleDragEnter}
    ondragover={handleDragOver}
    ondragleave={handleDragLeave}
    ondrop={handleDrop}>
    {#if header}
        <!-- Hidden rather than removed in search mode, so the box stays put. -->
        <div
            class={cn(
                'bg-muted mx-3.5 -mb-4 flex rounded-t-2xl px-2 pt-1 pb-5',
                inputMode === 'search' && 'invisible',
            )}>
            {@render header()}
        </div>
    {/if}
    <div
        bind:this={shellRef}
        data-mode={inputMode}
        ontransitionend={handleShellTransitionEnd}
        class={cn(
            // Smaller on phones, where the on-screen keyboard takes half the screen.
            'omni-composer-shell bg-card border-input ease-standard relative isolate flex max-h-[60dvh] min-h-0 w-full cursor-text flex-col overflow-hidden rounded-2xl border p-2.5 shadow-sm transition-[height,border-color,background-color] duration-200 data-[mode=search]:h-12 data-[mode=search]:min-h-0 data-[mode=search]:p-2 sm:max-h-96 sm:min-h-28',
            isDragging && 'border-primary bg-muted/50',
        )}
        onmousedown={focusEditorFromShell}
        onkeydown={handleKeyPress}
        role="presentation">
        {#if isDragging}
            <div
                class="bg-card/90 text-muted-foreground pointer-events-none absolute inset-0 z-10 flex items-center justify-center rounded-2xl text-sm font-medium">
                Drop files to attach
            </div>
        {/if}
        {#if attachments}
            <div class={cn('pb-1 empty:hidden', inputMode === 'search' && 'hidden')}>
                {@render attachments()}
            </div>
        {/if}
        <Search
            aria-hidden="true"
            class={cn(
                'text-muted-foreground ease-standard pointer-events-none absolute top-3.75 left-4 z-10 size-4 transition-opacity duration-150',
                inputMode === 'chat' && 'opacity-0',
            )} />
        <div
            class={cn(
                'ease-standard grid transition-[padding] duration-200',
                inputMode === 'search' ? 'pt-0.75 pr-8 pl-8' : 'px-1.5 pt-1',
            )}>
            {#if !value.trim() && mentionedDocs.length === 0}
                <span
                    aria-hidden="true"
                    class="text-faint-foreground pointer-events-none col-start-1 row-start-1 truncate text-base leading-6">
                    {placeholder}
                </span>
            {/if}
            <div
                bind:this={inputRef}
                oninput={handleInputChange}
                onfocus={handleFocus}
                onblur={handleBlur}
                onpaste={handlePaste}
                class={cn(
                    'col-start-1 row-start-1 cursor-text text-base leading-6 focus:outline-none',
                    inputMode === 'search'
                        ? 'max-h-6 min-h-6 [scrollbar-width:none] overflow-x-auto overflow-y-hidden whitespace-nowrap'
                        : 'max-h-[30dvh] min-h-6 overflow-y-auto break-words whitespace-pre-wrap sm:max-h-60 sm:min-h-12',
                )}
                contenteditable="plaintext-only"
                role="textbox"
                aria-label={ariaLabel ?? placeholder}
                aria-multiline={inputMode === 'chat'}>
            </div>
        </div>
        <div
            inert={inputMode === 'search'}
            class={cn(
                'ease-standard mt-auto flex h-8 w-full shrink-0 items-center gap-1 transition-[opacity,visibility] duration-100 pointer-coarse:h-9',
                showStop && showSend ? 'pr-19 pointer-coarse:pr-21' : 'pr-10 pointer-coarse:pr-11',
                inputMode === 'search' ? 'invisible opacity-0' : 'delay-100',
            )}>
            {#if onAttachClick && addMenuItems}
                <DropdownMenu.Root bind:open={addMenuOpen}>
                    <DropdownMenu.Trigger>
                        {#snippet child({ props })}
                            <Button
                                {...props}
                                type="button"
                                size="icon-sm"
                                variant="ghost"
                                class={cn(
                                    'text-muted-foreground cursor-pointer pointer-coarse:size-9',
                                    addMenuOpen && 'bg-accent text-foreground',
                                )}
                                onclick={(e) => {
                                    e.stopPropagation()
                                    ;(props.onclick as ((e: MouseEvent) => void) | undefined)?.(e)
                                }}
                                aria-label="Add files or a folder">
                                <Plus class="size-4" />
                            </Button>
                        {/snippet}
                    </DropdownMenu.Trigger>
                    <DropdownMenu.Content
                        align="start"
                        class="w-72 data-[state=closed]:animate-none data-[state=open]:animate-none">
                        <DropdownMenu.Item onclick={() => onAttachClick()}>
                            <Paperclip />
                            Attach files
                        </DropdownMenu.Item>
                        <DropdownMenu.Separator />
                        {@render addMenuItems({ close: () => (addMenuOpen = false) })}
                    </DropdownMenu.Content>
                </DropdownMenu.Root>
            {:else if onAttachClick}
                <Tooltip.Provider delayDuration={300}>
                    <Tooltip.Root>
                        <Tooltip.Trigger>
                            {#snippet child({ props })}
                                <Button
                                    {...props}
                                    type="button"
                                    size="icon-sm"
                                    variant="ghost"
                                    class="text-muted-foreground cursor-pointer pointer-coarse:size-9"
                                    onclick={(e) => {
                                        e.stopPropagation()
                                        onAttachClick()
                                    }}
                                    aria-label="Attach files">
                                    <Plus class="size-4" />
                                </Button>
                            {/snippet}
                        </Tooltip.Trigger>
                        <Tooltip.Content>Attach files</Tooltip.Content>
                    </Tooltip.Root>
                </Tooltip.Provider>
            {/if}
            {#if toolbar}
                <!-- Enter on these buttons must not reach the composer, which would send. -->
                <div
                    class="flex shrink-0"
                    role="presentation"
                    onkeydown={(e) => e.stopPropagation()}>
                    {@render toolbar()}
                </div>
            {/if}
            <div class="ml-auto flex min-w-0 items-center gap-1">
                {#if fixedModelLabel}
                    <span
                        class="text-muted-foreground max-w-60 truncate px-2 text-sm"
                        title={fixedModelLabel}>
                        {fixedModelLabel}
                    </span>
                {/if}
                {#if showModelSelector}
                    <Select.Root
                        type="single"
                        value={selectedModelId ?? undefined}
                        onValueChange={(v) => {
                            if (v && onModelChange) onModelChange(v)
                        }}>
                        <Select.Trigger
                            size="sm"
                            class="omni-composer-model hover:bg-accent data-[state=open]:bg-accent data-[state=open]:text-foreground text-muted-foreground h-8 max-w-60 min-w-0 cursor-pointer overflow-hidden border-none bg-transparent text-sm shadow-none"
                            title={selectedModelName ?? 'Select model'}
                            onclick={(e) => e.stopPropagation()}>
                            <span class="truncate">
                                {selectedModelName ?? 'Select model'}
                            </span>
                        </Select.Trigger>
                        <Select.Content class="max-h-96 w-3xs" align="end">
                            {#if autoAvailable}
                                <Select.Item
                                    class="cursor-pointer"
                                    value={AUTO_MODEL_ID}
                                    label="Auto">
                                    Auto
                                </Select.Item>
                                <Select.Separator />
                            {/if}
                            {#each groupedModels as [provider, providerModels] (provider)}
                                <Select.Group>
                                    <Select.GroupHeading>
                                        {formatProviderName(provider)}
                                    </Select.GroupHeading>
                                    {#each providerModels as model (model.id)}
                                        <Select.Item
                                            class="cursor-pointer"
                                            value={model.id}
                                            title={model.displayName}>
                                            <span class="truncate">{model.displayName}</span>
                                        </Select.Item>
                                    {/each}
                                </Select.Group>
                            {/each}
                        </Select.Content>
                    </Select.Root>
                {/if}
            </div>
        </div>
        <div
            class={cn(
                'ease-standard absolute right-2 bottom-2 z-10 flex gap-1 transition-transform duration-200',
                inputMode === 'search' ? 'translate-y-px' : '-translate-x-0.5 -translate-y-0.5',
            )}>
            {#if showStop}
                {#if stopInProgress}
                    <Button
                        size="icon"
                        class="omni-composer-send size-8 cursor-pointer rounded-md pointer-coarse:size-9"
                        disabled>
                        <Loader2 class="size-4 animate-spin" />
                    </Button>
                {:else}
                    <Button
                        size="icon"
                        variant={showSend ? 'outline' : 'default'}
                        class={cn(
                            'omni-composer-send size-8 cursor-pointer rounded-md pointer-coarse:size-9',
                            !showSend && 'bg-foreground text-background hover:bg-foreground/90',
                        )}
                        onclick={handleStopClick}
                        aria-label="Stop response">
                        <Square class="size-4 fill-current" />
                    </Button>
                {/if}
            {/if}
            {#if showSend}
                <Button
                    size="icon"
                    class="omni-composer-send relative size-8 cursor-pointer rounded-md disabled:opacity-40 pointer-coarse:size-9"
                    onclick={handleSubmitClick}
                    aria-label={inputMode === 'search' ? 'Search' : 'Send'}
                    disabled={!effectiveEligibility ||
                        disabled ||
                        isLoading ||
                        (canSubmit !== undefined && !canSubmit)}>
                    {#if isLoading}
                        <Loader2 class="size-4 animate-spin" />
                    {:else}
                        <ArrowUp
                            class={cn(
                                'ease-standard absolute size-4 transition-opacity duration-150',
                                inputMode === 'search' && 'opacity-0',
                            )} />
                        <ArrowRight
                            class={cn(
                                'ease-standard absolute size-4 transition-opacity duration-150',
                                inputMode === 'chat' && 'opacity-0',
                            )} />
                    {/if}
                </Button>
            {/if}
        </div>
    </div>

    {#if effectivePopoverItems.length > 0}
        <Popover.Root open={effectiveShowPopover}>
            <Popover.Content
                class="omni-composer-popover w-(--bits-popover-anchor-width) rounded-xl p-0"
                align="start"
                sideOffset={8}
                trapFocus={false}
                customAnchor={popoverContainer}
                onOpenAutoFocus={(e) => {
                    e.preventDefault()
                }}
                onCloseAutoFocus={(e) => {
                    e.preventDefault()
                }}
                onFocusOutside={(e) => e.preventDefault()}>
                <div class="py-2">
                    {#each effectivePopoverItems as item, i (i)}
                        <button
                            class={cn(
                                'hover:bg-accent hover:text-accent-foreground focus:bg-accent focus:text-accent-foreground w-full cursor-pointer px-4 py-2.5 text-left text-sm transition-colors focus:outline-none',
                                mentionActive &&
                                    i === mentionHighlightIndex &&
                                    'bg-accent text-accent-foreground',
                            )}
                            onmousedown={(event) => {
                                if (mentionActive) event.preventDefault()
                            }}
                            onclick={() => handlePopoverItemClick(item)}>
                            <div class="flex items-center gap-3">
                                {#if item.iconPath}
                                    <img
                                        src={item.iconPath}
                                        alt=""
                                        class="h-4 w-4 shrink-0 object-contain" />
                                {:else if item.icon}
                                    <svelte:component
                                        this={item.icon}
                                        class="text-muted-foreground h-4 w-4 shrink-0" />
                                {/if}
                                <span
                                    class="text-muted-foreground flex-1 truncate overflow-hidden text-sm"
                                    >{item.label}</span>
                            </div>
                        </button>
                    {/each}
                </div>
            </Popover.Content>
        </Popover.Root>
    {/if}
</div>
