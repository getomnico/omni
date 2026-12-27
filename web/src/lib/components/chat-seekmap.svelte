<script lang="ts">
    import { MediaQuery } from 'svelte/reactivity'
    import { fade } from 'svelte/transition'
    import type { ProcessedMessage } from '$lib/types/message'
    import { buildSeekmapTurns, questionPreview, replyPreview } from '$lib/utils/chat-seekmap'
    import { cn } from '$lib/utils'

    type Props = {
        messages: ProcessedMessage[]
        // Ticks rise towards a pointer anywhere over this element.
        area: HTMLElement | undefined
        scroller: HTMLElement | undefined
        content: HTMLElement | undefined
        cleanReply: (text: string) => string
    }

    let { messages, area, scroller, content, cleanReply }: Props = $props()

    const MIN_TURNS = 3
    // Tick lengths, as fractions of the longest.
    const REST_LENGTH = 0.25
    const CURRENT_LENGTH = 0.5
    // In rem, so the effect follows the user's text size.
    const SPREAD = 1.25
    const REACH = 4
    const JUMP_MARGIN = 1.5

    const reducedMotion = new MediaQuery('prefers-reduced-motion: reduce')

    let turns = $derived(buildSeekmapTurns(messages))
    let list: HTMLOListElement | undefined = $state()
    let currentIndex = $state(0)
    let pointer = $state<{ offset: number; strength: number } | null>(null)
    let hovering = $state(false)
    let focusedIndex = $state<number | null>(null)
    let areaHeight = $state(0)
    let listTop = $state(0)
    let listRect = $state.raw<DOMRect | null>(null)
    let preview: HTMLButtonElement | undefined = $state()
    let dismissed = $state(false)
    let previewHeight = $state(0)
    let rem = $state(0)

    let listHeight = $derived(listRect?.height ?? 0)
    let enabled = $derived(turns.length >= MIN_TURNS)
    let pointedIndex = $derived(
        pointer && listHeight > 0
            ? clamp(Math.floor((pointer.offset / listHeight) * turns.length), 0, turns.length - 1)
            : null,
    )
    let activeIndex = $derived(hovering ? pointedIndex : dismissed ? null : focusedIndex)
    let activeTurn = $derived(activeIndex === null ? null : (turns[activeIndex] ?? null))
    let tabStop = $derived(Math.min(focusedIndex ?? currentIndex, turns.length - 1))
    let previewTop = $derived.by(() => {
        if (activeIndex === null) return 0
        const tick = listTop + ((activeIndex + 0.5) * listHeight) / turns.length
        return clamp(tick - previewHeight / 2, 0, Math.max(0, areaHeight - previewHeight))
    })

    function clamp(value: number, min: number, max: number): number {
        return Math.min(Math.max(value, min), max)
    }

    function tickLength(index: number): number {
        const rest = index === currentIndex ? CURRENT_LENGTH : REST_LENGTH
        if (reducedMotion.current || (focusedIndex !== null && !pointer)) {
            return index === activeIndex ? 1 : rest
        }
        if (!pointer) return rest
        const center = ((index + 0.5) * listHeight) / turns.length
        const distance = (center - pointer.offset) / (SPREAD * rem)
        const boost = (1 - rest) * pointer.strength * Math.exp(-(distance ** 2))
        return boost < 0.01 ? rest : rest + boost
    }

    // Cached, so pointer moves never force a layout of a long chat.
    function measure() {
        if (!area || !list) return
        const areaRect = area.getBoundingClientRect()
        listRect = list.getBoundingClientRect()
        areaHeight = areaRect.height
        listTop = listRect.top - areaRect.top
        rem = Number.parseFloat(getComputedStyle(document.documentElement).fontSize)
    }

    function trackPointer(event: PointerEvent) {
        // The list has no height on narrow and touch screens, where it is hidden.
        if (!list || !listRect || listHeight === 0 || event.pointerType === 'touch') return
        const target = event.target as Node
        // Frozen over the preview, so it can be read and clicked.
        if (preview?.contains(target)) return
        hovering = list.contains(target)
        const beyond = Math.max(0, event.clientX - listRect.right)
        const outside = Math.max(0, listRect.top - event.clientY, event.clientY - listRect.bottom)
        const strength =
            clamp(1 - beyond / (REACH * rem), 0, 1) * clamp(1 - outside / (REACH * rem), 0, 1)
        pointer = strength > 0 ? { offset: event.clientY - listRect.top, strength } : null
    }

    // The overlay sits beside the scroller, so the wheel would otherwise do nothing over it.
    function forwardWheel(event: WheelEvent) {
        const unit = event.deltaMode === WheelEvent.DOM_DELTA_LINE ? rem : 1
        scroller?.scrollBy({ top: event.deltaY * unit })
    }

    function questions(): HTMLElement[] {
        return Array.from(content?.querySelectorAll<HTMLElement>('[data-seekmap-key]') ?? [])
    }

    function updateCurrent() {
        if (!scroller) return
        const { top, height } = scroller.getBoundingClientRect()
        const atBottom = scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight - 1
        const rows = questions()
        const passed = rows.findLastIndex(
            (row) => row.getBoundingClientRect().top - top <= height / 3,
        )
        currentIndex = atBottom ? Math.max(0, rows.length - 1) : Math.max(0, passed)
    }

    function jumpTo(index: number) {
        const row = questions()[index]
        if (!scroller || !row) return
        const offset = row.getBoundingClientRect().top - scroller.getBoundingClientRect().top
        scroller.scrollTo({
            top: scroller.scrollTop + offset - JUMP_MARGIN * rem,
            behavior: reducedMotion.current ? 'auto' : 'smooth',
        })
    }

    function handleKeyDown(event: KeyboardEvent) {
        if (event.key === 'Escape' && focusedIndex !== null && !dismissed) {
            // The chat page stops the running answer on Escape.
            event.stopPropagation()
            dismissed = true
            return
        }
        const last = turns.length - 1
        const from = focusedIndex ?? tabStop
        const targets: Record<string, number> = {
            ArrowUp: Math.max(0, from - 1),
            ArrowDown: Math.min(last, from + 1),
            Home: 0,
            End: last,
        }
        const target = targets[event.key]
        if (target === undefined) return
        event.preventDefault()
        list?.querySelectorAll('button')[target]?.focus()
    }

    $effect(() => {
        if (!area) return
        const element = area
        const leave = () => {
            pointer = null
            hovering = false
        }
        element.addEventListener('pointermove', trackPointer)
        element.addEventListener('pointerleave', leave)
        return () => {
            element.removeEventListener('pointermove', trackPointer)
            element.removeEventListener('pointerleave', leave)
        }
    })

    $effect(() => {
        if (!area || !list) return
        const observer = new ResizeObserver(measure)
        observer.observe(area)
        observer.observe(list)
        return () => observer.disconnect()
    })

    $effect(() => {
        if (!scroller || !content || !enabled) return
        const element = scroller
        let frame: number | null = null
        const schedule = () => {
            frame ??= requestAnimationFrame(() => {
                frame = null
                updateCurrent()
            })
        }
        const observer = new ResizeObserver(schedule)
        observer.observe(content)
        observer.observe(element)
        element.addEventListener('scroll', schedule, { passive: true })
        return () => {
            if (frame !== null) cancelAnimationFrame(frame)
            observer.disconnect()
            element.removeEventListener('scroll', schedule)
        }
    })
</script>

{#if enabled}
    <!-- Only where the chat column leaves a gutter and there is a pointer that can hover. -->
    <div class="@container pointer-events-none absolute inset-0 z-30">
        <nav
            aria-label="Messages in this chat"
            class="can-hover:@4xl:flex absolute top-12 bottom-40 left-0 hidden flex-col justify-center">
            <ol
                bind:this={list}
                class="pointer-events-auto flex max-h-full flex-col pl-2"
                onwheel={forwardWheel}>
                {#each turns as turn, i (turn.key)}
                    <li class="flex h-2 min-h-0 shrink">
                        <button
                            type="button"
                            class="focus-visible:ring-ring focus-visible:ring-offset-background flex w-8 cursor-pointer items-center rounded-sm outline-none focus-visible:ring-2 focus-visible:ring-offset-2"
                            tabindex={i === tabStop ? 0 : -1}
                            aria-label={`Message ${i + 1} of ${turns.length}: ${questionPreview(turn)}`}
                            aria-current={i === currentIndex ? 'location' : undefined}
                            onclick={() => jumpTo(i)}
                            onkeydown={handleKeyDown}
                            onfocus={(event) => {
                                if (!event.currentTarget.matches(':focus-visible')) return
                                measure()
                                focusedIndex = i
                                dismissed = false
                            }}
                            onblur={() => (focusedIndex = null)}>
                            <span
                                class={cn(
                                    'ease-standard h-0.5 w-full origin-left transition-[transform,background-color] duration-150',
                                    i === activeIndex
                                        ? 'bg-foreground'
                                        : i === currentIndex
                                          ? activeIndex === null
                                              ? 'bg-foreground'
                                              : 'bg-muted-foreground'
                                          : 'bg-input',
                                )}
                                style:transform={`scaleX(${tickLength(i)})`}></span>
                        </button>
                    </li>
                {/each}
            </ol>
        </nav>

        {#if activeTurn && activeIndex !== null}
            {@const reply = replyPreview(activeTurn, cleanReply)}
            {@const index = activeIndex}
            <!-- A pointer shortcut; the tick's button already says and does the same. -->
            <button
                type="button"
                tabindex="-1"
                aria-hidden="true"
                bind:this={preview}
                onmousedown={(event) => event.preventDefault()}
                onwheel={forwardWheel}
                transition:fade={{ duration: reducedMotion.current ? 0 : 150 }}
                bind:clientHeight={previewHeight}
                class="bg-popover text-popover-foreground border-border ease-standard can-hover:@4xl:block pointer-events-auto absolute left-10 hidden w-72 cursor-pointer rounded-lg border px-3 py-2 text-left text-sm shadow-md transition-[top] duration-150"
                style:top={`${previewTop}px`}
                onclick={() => jumpTo(index)}>
                <span class="block truncate font-medium">{questionPreview(activeTurn)}</span>
                {#if reply}
                    <span class="text-muted-foreground mt-1 line-clamp-3 break-words">{reply}</span>
                {/if}
            </button>
        {/if}
    </div>
{/if}
