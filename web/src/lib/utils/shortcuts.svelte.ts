const platform = $state({ apple: true })

/** Called once in the browser. Server-rendered labels use the Mac keys until then. */
export function detectShortcutPlatform(): void {
    const name = navigator.platform
    platform.apple = /mac|iphone|ipad/i.test(name)
}

/** A Cmd shortcut's label on Macs, or the Ctrl one elsewhere, such as ⇧⌘O or Ctrl+Shift+O. */
export function shortcutLabel(key: string, options: { shift?: boolean } = {}): string {
    if (platform.apple) return `${options.shift ? '⇧' : ''}⌘${key}`
    return `Ctrl+${options.shift ? 'Shift+' : ''}${key}`
}
