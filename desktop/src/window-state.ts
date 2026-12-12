import { app, BrowserWindow, Rectangle, screen } from 'electron';
import { readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

export interface WindowState {
    bounds: Rectangle;
    maximized: boolean;
}

const DEFAULT_SIZE = { width: 1280, height: 860 };

function statePath(): string {
    return join(app.getPath('userData'), 'window-state.json');
}

function isRectangle(value: unknown): value is Rectangle {
    if (typeof value !== 'object' || value === null) return false;
    const r = value as Record<string, unknown>;
    return ['x', 'y', 'width', 'height'].every((k) => typeof r[k] === 'number');
}

function parseState(raw: string): WindowState | null {
    const parsed: unknown = JSON.parse(raw);
    if (typeof parsed !== 'object' || parsed === null) return null;
    const { bounds, maximized } = parsed as Record<string, unknown>;
    if (!isRectangle(bounds) || typeof maximized !== 'boolean') return null;
    return { bounds, maximized };
}

/** A saved position is dropped if no current display shows enough of it (e.g. a monitor was unplugged). */
function isVisible(bounds: Rectangle): boolean {
    return screen.getAllDisplays().some(({ workArea }) => {
        const overlapX =
            Math.min(bounds.x + bounds.width, workArea.x + workArea.width) -
            Math.max(bounds.x, workArea.x);
        const overlapY =
            Math.min(bounds.y + bounds.height, workArea.y + workArea.height) -
            Math.max(bounds.y, workArea.y);
        return overlapX >= 100 && overlapY >= 50;
    });
}

export function loadWindowState(): { bounds: Partial<Rectangle>; maximized: boolean } {
    let state: WindowState | null = null;
    try {
        state = parseState(readFileSync(statePath(), 'utf8'));
    } catch {
        state = null;
    }
    if (!state) return { bounds: DEFAULT_SIZE, maximized: false };
    if (!isVisible(state.bounds)) {
        return {
            bounds: { width: state.bounds.width, height: state.bounds.height },
            maximized: state.maximized,
        };
    }
    return state;
}

export function trackWindowState(win: BrowserWindow): void {
    const save = () => {
        const state: WindowState = {
            bounds: win.getNormalBounds(),
            maximized: win.isMaximized(),
        };
        try {
            writeFileSync(statePath(), JSON.stringify(state));
        } catch (err) {
            console.error('Failed to save window state', err);
        }
    };
    win.on('close', save);
}
