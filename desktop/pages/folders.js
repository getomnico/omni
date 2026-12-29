'use strict';

const api = window.omniFolders;

const TOOL_LABELS = {
    local_list_dir: 'List',
    local_glob: 'Find files',
    local_grep: 'Search',
    local_read_file: 'Read',
    local_edit_file: 'Edit',
    local_write_file: 'Write',
    local_run_command: 'Run command',
};

function formatBytes(bytes) {
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function cell(text, className) {
    const td = document.createElement('td');
    td.textContent = text;
    if (className) td.className = className;
    return td;
}

function renderFolders(folders) {
    const list = document.getElementById('folders');
    const template = document.getElementById('folder-row');
    list.replaceChildren();
    for (const folder of folders) {
        const row = template.content.cloneNode(true);
        const field = (name) => row.querySelector(`[data-field="${name}"]`);
        field('label').textContent = folder.label;
        field('path').textContent = folder.path;
        field('path').title = 'Show in file manager';
        field('path').addEventListener('click', () => api.reveal(folder.rootId));
        field('readOnly').checked = folder.readOnly;
        field('readOnly').addEventListener('change', (e) =>
            api.setReadOnly(folder.rootId, e.target.checked).then(apply),
        );
        field('allowEnvFiles').checked = folder.allowEnvFiles;
        field('allowEnvFiles').addEventListener('change', (e) =>
            api.setAllowEnvFiles(folder.rootId, e.target.checked).then(apply),
        );
        field('allowCommands').checked = folder.allowCommands;
        field('allowCommands').disabled = folder.readOnly;
        if (folder.readOnly) field('commandsLabel').title = 'Not available for read-only folders';
        field('allowCommands').addEventListener('change', (e) =>
            api.setAllowCommands(folder.rootId, e.target.checked).then(apply),
        );
        field('prefixes').hidden = !folder.allowCommands || folder.commandPrefixes.length === 0;
        for (const prefix of folder.commandPrefixes) {
            const item = document.createElement('li');
            const code = document.createElement('code');
            code.textContent = prefix;
            const remove = document.createElement('button');
            remove.type = 'button';
            remove.className = 'link';
            remove.textContent = 'Remove';
            remove.addEventListener('click', () => api.removePrefix(folder.rootId, prefix).then(apply));
            item.append(code, ' ', remove);
            field('prefixList').appendChild(item);
        }
        field('remove').addEventListener('click', () => api.remove(folder.rootId).then(apply));
        list.appendChild(row);
    }
    document.getElementById('no-folders').hidden = folders.length > 0;
}

function resultText(entry) {
    const result = entry.ok ? formatBytes(entry.resultBytes) : 'Refused or failed';
    return entry.note ? `${entry.note} · ${result}` : result;
}

function renderLog(entries) {
    const body = document.getElementById('log');
    body.replaceChildren();
    for (const entry of entries) {
        const tr = document.createElement('tr');
        tr.append(
            cell(new Date(entry.time).toLocaleString()),
            cell(TOOL_LABELS[entry.tool] ?? entry.tool),
            cell(entry.folder),
            cell(entry.path, 'path'),
            cell(resultText(entry), entry.ok ? '' : 'failed'),
        );
        body.appendChild(tr);
    }
    document.getElementById('no-log').hidden = entries.length > 0;
}

function renderStatus(state) {
    const status = document.getElementById('status');
    if (state.workspace === null) status.textContent = 'Sign in to a workspace to use these folders.';
    else if (state.connected) status.textContent = `Connected to ${state.workspace}`;
    else status.textContent = `Not connected to ${state.workspace} right now`;
}

function apply(state) {
    renderStatus(state);
    renderFolders(state.folders);
    renderLog(state.log);
}

function render() {
    return api.state().then(apply);
}

document.getElementById('add').addEventListener('click', () => api.add().then(apply));
api.onChange(render);
render();
