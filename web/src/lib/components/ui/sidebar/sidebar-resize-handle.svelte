<script lang="ts">
	import { onDestroy } from "svelte";
	import { cn } from "$lib/utils.js";
	import {
		SIDEBAR_ID,
		SIDEBAR_WIDTH_DEFAULT_REM,
		SIDEBAR_WIDTH_KEY_STEP_REM,
		SIDEBAR_WIDTH_MAX_REM,
		SIDEBAR_WIDTH_MIN_REM,
	} from "./constants.js";
	import { useSidebar } from "./context.svelte.js";
	import { clampSidebarWidth } from "./width.js";

	// Past this fraction of the minimum width, releasing the handle collapses the sidebar.
	const COLLAPSE_THRESHOLD = 0.75;
	const DRAG_BODY_CLASSES = ["select-none", "cursor-col-resize"];

	const sidebar = useSidebar();

	let dragStartX = 0;
	let dragStartRem = 0;
	let rawRem = 0;

	function pxPerRem(): number {
		return parseFloat(getComputedStyle(document.documentElement).fontSize);
	}

	function stopDragging() {
		sidebar.resizing = false;
		sidebar.collapsing = false;
		document.body.classList.remove(...DRAG_BODY_CLASSES);
	}

	function handlePointerDown(event: PointerEvent) {
		if (event.button !== 0) return;
		event.preventDefault();
		(event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
		dragStartX = event.clientX;
		dragStartRem = sidebar.width;
		rawRem = sidebar.width;
		sidebar.resizing = true;
		document.body.classList.add(...DRAG_BODY_CLASSES);
	}

	function handlePointerMove(event: PointerEvent) {
		if (!sidebar.resizing) return;
		rawRem = dragStartRem + (event.clientX - dragStartX) / pxPerRem();
		sidebar.collapsing = rawRem < SIDEBAR_WIDTH_MIN_REM * COLLAPSE_THRESHOLD;
		sidebar.setWidth(clampSidebarWidth(rawRem));
	}

	function endDrag(event: PointerEvent) {
		if (!sidebar.resizing) return;
		const collapse = sidebar.collapsing;
		stopDragging();
		(event.currentTarget as HTMLElement).releasePointerCapture(event.pointerId);
		if (collapse) {
			// Keep the pre-drag width so re-expanding restores it.
			sidebar.setWidth(dragStartRem);
			sidebar.commitWidth(dragStartRem);
			sidebar.setOpen(false);
		} else {
			sidebar.commitWidth(sidebar.width);
		}
	}

	// The pointer capture can vanish without a pointerup (the handle unmounts, the tab loses it).
	function handleLostPointerCapture() {
		if (!sidebar.resizing) return;
		stopDragging();
		sidebar.commitWidth(sidebar.width);
	}

	onDestroy(() => {
		if (sidebar.resizing) stopDragging();
	});

	function step(rem: number) {
		const next = clampSidebarWidth(rem);
		sidebar.setWidth(next);
		sidebar.commitWidth(next);
	}

	function handleKeydown(event: KeyboardEvent) {
		if (event.key === "ArrowLeft") step(sidebar.width - SIDEBAR_WIDTH_KEY_STEP_REM);
		else if (event.key === "ArrowRight") step(sidebar.width + SIDEBAR_WIDTH_KEY_STEP_REM);
		else if (event.key === "Home") step(SIDEBAR_WIDTH_MIN_REM);
		else if (event.key === "End") step(SIDEBAR_WIDTH_MAX_REM);
		else if (event.key === "Enter") sidebar.setOpen(false);
		else return;
		event.preventDefault();
	}
</script>

<!-- A focusable separator is the ARIA pattern for a splitter. -->
<!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions -->
<div
	role="separator"
	aria-orientation="vertical"
	aria-label="Resize sidebar"
	aria-controls={SIDEBAR_ID}
	aria-valuenow={Math.round(sidebar.width)}
	aria-valuetext="{Math.round(sidebar.width)} rem"
	aria-valuemin={SIDEBAR_WIDTH_MIN_REM}
	aria-valuemax={SIDEBAR_WIDTH_MAX_REM}
	tabindex="0"
	data-dragging={sidebar.resizing}
	class={cn(
		"focus-visible:after:bg-ring hover:after:bg-ring/40 data-[dragging=true]:after:bg-ring absolute inset-y-0 -right-1.5 z-20 w-2 cursor-col-resize touch-none outline-none",
		"after:absolute after:inset-y-0 after:left-0.25 after:w-0.5 after:transition-colors after:duration-150",
	)}
	onpointerdown={handlePointerDown}
	onpointermove={handlePointerMove}
	onpointerup={endDrag}
	onpointercancel={endDrag}
	onlostpointercapture={handleLostPointerCapture}
	onkeydown={handleKeydown}
	ondblclick={() => step(SIDEBAR_WIDTH_DEFAULT_REM)}
></div>
