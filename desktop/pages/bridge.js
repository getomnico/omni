'use strict';

// The app's own pages reach it through Tauri's IPC. The workspace page has no capability for
// these commands, and each command also checks which window is asking.
(() => {
    const invoke = (cmd, args) => window.__TAURI_INTERNALS__.invoke(cmd, args);
    const folders = (request) => invoke('folders_action', { request });

    window.omniShell = {
        action: (action, server) => invoke('shell_action', { action, server: server ?? null }),
    };

    window.omniFolders = {
        state: () => folders({ action: 'state' }),
        add: () => folders({ action: 'add' }),
        remove: (rootId) => folders({ action: 'remove', rootId }),
        reveal: (rootId) => folders({ action: 'reveal', rootId }),
        setReadOnly: (rootId, readOnly) => folders({ action: 'set', rootId, readOnly }),
        setAllowEnvFiles: (rootId, allowEnvFiles) => folders({ action: 'set', rootId, allowEnvFiles }),
        setAllowCommands: (rootId, allowCommands) => folders({ action: 'set', rootId, allowCommands }),
        removePrefix: (rootId, prefix) => folders({ action: 'remove-prefix', rootId, prefix }),
        onChange: (callback) => {
            let version = 0;
            const wait = () =>
                invoke('folders_wait', { version })
                    .then((next) => {
                        if (next !== version) {
                            version = next;
                            callback();
                        }
                        wait();
                    })
                    .catch(() => setTimeout(wait, 2000));
            wait();
        },
    };

    window.omniApproval = {
        get: () => invoke('approval_get'),
        answer: (run, alwaysAllow) => invoke('approval_answer', { run, alwaysAllow }),
    };
})();
