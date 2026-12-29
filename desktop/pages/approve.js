'use strict';

const approval = window.omniApproval;
let question = null;

// Control and text-direction characters could make one path look like another, so they're
// shown as escapes.
function visible(text) {
    return text.replace(
        /[\u0000-\u001f\u007f\u200e\u200f\u202a-\u202e\u2066-\u2069]/g,
        (c) => '\\u' + c.charCodeAt(0).toString(16).padStart(4, '0'),
    );
}

function answer(accept) {
    for (const button of document.querySelectorAll('button')) button.disabled = true;
    const box = question.querySelector('input[type="checkbox"]');
    approval.answer(accept, accept && box !== null && box.checked);
}

function showCommand(view) {
    document.getElementById('command').textContent = view.command;
    if (view.offeredPrefix !== null) {
        document.getElementById('prefix').textContent = view.offeredPrefix;
        document.getElementById('always').hidden = false;
    } else if (view.noPrefixReason !== null) {
        const note = document.getElementById('no-prefix');
        note.textContent = `It can't be always allowed because ${view.noPrefixReason}.`;
        note.hidden = false;
    }
    return document.getElementById('command-question');
}

function showEdit(view) {
    document.title = 'Change a file?';
    document.getElementById('edit-verb').textContent = view.isWrite
        ? view.replaces
            ? 'Replace'
            : 'Create'
        : 'Edit';
    document.getElementById('path').textContent = visible(view.path);
    const diff = document.getElementById('diff');
    for (const line of view.lines) {
        const row = document.createElement('span');
        row.className = line.kind;
        row.textContent = `${line.kind === 'removed' ? '-' : '+'} ${line.text}`;
        diff.append(row);
    }
    if (view.lines.length === 0) diff.textContent = view.isWrite ? '(an empty file)' : '(no text)';
    if (view.hiddenLines > 0) {
        const note = document.getElementById('hidden-lines');
        note.textContent = `${view.hiddenLines} more ${view.hiddenLines === 1 ? 'line' : 'lines'} not shown.`;
        note.hidden = false;
    }
    return document.getElementById('edit-question');
}

approval.get().then(
    (view) => {
        if (view.kind === 'edit') question = showEdit(view);
        else if (view.kind === 'command') question = showCommand(view);
        else return window.close();
        for (const folder of question.querySelectorAll('.folder')) folder.textContent = view.folderLabel;
        question.querySelector('.accept').addEventListener('click', () => answer(true));
        question.querySelector('.decline').addEventListener('click', () => answer(false));
        question.hidden = false;
        question.querySelector('.decline').focus();
    },
    () => window.close(),
);

document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && question !== null) answer(false);
});
