<script lang="ts">
	import { cn } from "$lib/utils.js";
	import {
		SIDEBAR_WIDTH_DEFAULT_REM,
		SIDEBAR_WIDTH_KEY_STEP_REM,
		SIDEBAR_WIDTH_MAX_REM,
		SIDEBAR_WIDTH_MIN_REM,
	} from "./constants.js";
	import { clampSidebarWidth, useSidebar } from "./context.svelte.js";

	// Past this fraction of the minimum width, releasing the handle collapses the sidebar.
	const COLLAPSE_THRESHOLD = 0.75;

	const sidebar = useSidebar();

	let dragStartX = 0;
	let dragStartRem = 0;
	let rawRem = 0;

	function pxPerRem(): number {
		return parseFloat(getComputedStyle(document.documentElement).fontSize);
	}

	function handlePointerDown(event: PointerEvent) {
		if (event.button !== 0) return;
		event.preventDefault();
		(event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
		dragStartX = event.clientX;
		dragStartRem = sidebar.width;
		rawRem = sidebar.width;
		sidebar.resizing = true;
		document.body.classList.add("select-none", "cursor-col-resize");
	}

	function handlePointerMove(event: PointerEvent) {
		if (!sidebar.resizing) return;
		rawRem = dragStartRem + (event.clientX - dragStartX) / pxPerRem();
		sidebar.setWidth(clampSidebarWidth(rawRem));
	}

	function endDrag(event: PointerEvent) {
		if (!sidebar.resizing) return;
		(event.currentTarget as HTMLElement).releasePointerCapture(event.pointerId);
		sidebar.resizing = false;
		document.body.classList.remove("select-none", "cursor-col-resize");
		if (rawRem < SIDEBAR_WIDTH_MIN_REM * COLLAPSE_THRESHOLD) {
			sidebar.setOpen(false);
		}
		sidebar.commitWidth(sidebar.width);
	}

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
	aria-valuenow={Math.round(sidebar.width)}
	aria-valuemin={SIDEBAR_WIDTH_MIN_REM}
	aria-valuemax={SIDEBAR_WIDTH_MAX_REM}
	tabindex="0"
	data-dragging={sidebar.resizing}
	class={cn(
		"focus-visible:after:bg-ring hover:after:bg-ring/40 data-[dragging=true]:after:bg-ring absolute inset-y-0 -right-1 z-20 w-2 cursor-col-resize outline-none",
		"after:absolute after:inset-y-0 after:left-1/2 after:w-0.5 after:-translate-x-1/2 after:transition-colors after:duration-150",
	)}
	onpointerdown={handlePointerDown}
	onpointermove={handlePointerMove}
	onpointerup={endDrag}
	onpointercancel={endDrag}
	onkeydown={handleKeydown}
	ondblclick={() => step(SIDEBAR_WIDTH_DEFAULT_REM)}
></div>
