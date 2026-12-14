'use strict';

const approval = window.omniApproval;

function answer(run) {
    for (const button of document.querySelectorAll('button')) button.disabled = true;
    approval.answer(run, run && document.getElementById('always-allow').checked);
}

approval.get().then(
    (view) => {
        document.getElementById('folder').textContent = view.folderLabel;
        document.getElementById('command').textContent = view.command;
        if (view.offeredPrefix !== null) {
            document.getElementById('prefix').textContent = view.offeredPrefix;
            document.getElementById('always').hidden = false;
        } else if (view.noPrefixReason !== null) {
            const note = document.getElementById('no-prefix');
            note.textContent = `It can't be always allowed because ${view.noPrefixReason}.`;
            note.hidden = false;
        }
        document.getElementById('decline').focus();
    },
    () => window.close(),
);

document.getElementById('run').addEventListener('click', () => answer(true));
document.getElementById('decline').addEventListener('click', () => answer(false));
document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') answer(false);
});
