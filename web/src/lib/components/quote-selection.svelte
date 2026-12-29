<script lang="ts">
    import { Reply } from '@lucide/svelte'
    import { MediaQuery } from 'svelte/reactivity'
    import { Button } from '$lib/components/ui/button'
    import { cn } from '$lib/utils'

    interface Props {
        /** Only text selected inside this element can be quoted. */
        content: HTMLElement | undefined
        /** The element that scrolls `content`; the button hides with the selection. */
        scroller: HTMLElement | undefined
        /** Covers the bottom of `scroller`, so text behind it counts as out of view. */
        composer: HTMLElement | undefined
        onReply: (text: string) => void
    }

    let { content, scroller, composer, onReply }: Props = $props()

    type Target = { text: string; left: number; top: number; below: boolean }

    // Selection handles on touch screens report no pointer events, only a
    // stream of selection changes, so wait for it to settle.
    const SETTLE_MS = 200
    // Room the button needs above or below the selection.
    const CLEARANCE = 48

    // Touch browsers put their own copy menu above a selection.
    const coarsePointer = new MediaQuery('pointer: coarse')

    let target = $state<Target | null>(null)
    let buttonWidth = $state(0)
    let viewportWidth = $state(0)
    let pointerDown = false
    let settleTimer: ReturnType<typeof setTimeout> | undefined

    let left = $derived.by(() => {
        if (!target) return 0
        const half = buttonWidth / 2
        return Math.min(Math.max(target.left, half), viewportWidth - half)
    })

    function selectedText(selection: Selection, range: Range): string | null {
        if (!content || !content.contains(range.startContainer)) return null
        if (!content.contains(range.endContainer)) {
            // Triple-clicking the last paragraph ends the range outside `content`.
            const overflow = range.cloneRange()
            overflow.setStart(content, content.childNodes.length)
            if (overflow.toString().trim()) return null
        }
        return selection.toString().trim() || null
    }

    function update() {
        target = null
        const selection = window.getSelection()
        if (!selection || selection.isCollapsed || !scroller) return
        // A selection in the message editor is the user's own unsent text.
        if (document.activeElement instanceof HTMLTextAreaElement) return
        const range = selection.getRangeAt(0)
        const text = selectedText(selection, range)
        if (!text) return

        const rect = range.getBoundingClientRect()
        const view = scroller.getBoundingClientRect()
        const visibleBottom = composer?.getBoundingClientRect().top ?? view.bottom
        if (rect.bottom < view.top || rect.top > visibleBottom) return

        const below =
            (coarsePointer.current || rect.top - view.top < CLEARANCE) &&
            rect.bottom + CLEARANCE <= visibleBottom
        target = {
            text,
            left: rect.left + rect.width / 2,
            top: below ? rect.bottom : Math.max(rect.top, view.top + CLEARANCE),
            below,
        }
    }

    function scheduleUpdate(delay: number) {
        clearTimeout(settleTimer)
        settleTimer = setTimeout(update, delay)
    }

    function handleSelectionChange() {
        if (window.getSelection()?.isCollapsed) target = null
        else if (!pointerDown) scheduleUpdate(SETTLE_MS)
    }

    $effect(() => {
        const element = scroller
        if (!element) return
        const reposition = () => {
            if (target) update()
        }
        element.addEventListener('scroll', reposition, { passive: true })
        return () => element.removeEventListener('scroll', reposition)
    })

    $effect(() => () => clearTimeout(settleTimer))

    function reply(text: string) {
        window.getSelection()?.removeAllRanges()
        target = null
        onReply(text)
    }
</script>

<svelte:document
    onselectionchange={handleSelectionChange}
    onpointerdown={() => (pointerDown = true)}
    onpointerup={() => {
        pointerDown = false
        // After the click has collapsed or changed the selection.
        scheduleUpdate(0)
    }}
    onpointercancel={() => (pointerDown = false)}
    onkeydown={(e) => {
        if (e.key === 'Escape') target = null
    }} />
<svelte:window bind:innerWidth={viewportWidth} onresize={() => target && update()} />

<span class="sr-only" aria-live="polite">{target ? 'Reply button available' : ''}</span>

{#if target}
    {@const current = target}
    <div
        bind:offsetWidth={buttonWidth}
        class={cn(
            'fixed z-30 -translate-x-1/2',
            current.below ? 'translate-y-2' : '-translate-y-[calc(100%+0.5rem)]',
        )}
        style:left="{left}px"
        style:top="{current.top}px">
        <!-- Pressing the button must not clear the selection it quotes. -->
        <Button
            variant="outline"
            size="sm"
            class="bg-popover cursor-pointer shadow-md pointer-coarse:h-10"
            onpointerdown={(e: PointerEvent) => {
                e.preventDefault()
                e.stopPropagation()
            }}
            onmousedown={(e: MouseEvent) => e.preventDefault()}
            onclick={() => reply(current.text)}>
            <Reply class="size-4" />
            Reply
        </Button>
    </div>
{/if}
