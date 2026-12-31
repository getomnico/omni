import {
	SIDEBAR_WIDTH_DEFAULT_REM,
	SIDEBAR_WIDTH_MAX_REM,
	SIDEBAR_WIDTH_MIN_REM,
} from "./constants.js";

const COMMIT_STEP_REM = 0.25;

export function clampSidebarWidth(rem: number): number {
	return Math.min(SIDEBAR_WIDTH_MAX_REM, Math.max(SIDEBAR_WIDTH_MIN_REM, rem));
}

/** Width as remembered between visits: clamped and snapped to a quarter rem. */
export function roundSidebarWidth(rem: number): number {
	return clampSidebarWidth(Math.round(rem / COMMIT_STEP_REM) * COMMIT_STEP_REM);
}

export function parseSidebarWidth(raw: string | undefined): number {
	if (raw === undefined) return SIDEBAR_WIDTH_DEFAULT_REM;
	const parsed = Number(raw);
	return Number.isFinite(parsed) ? roundSidebarWidth(parsed) : SIDEBAR_WIDTH_DEFAULT_REM;
}
