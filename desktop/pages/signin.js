'use strict';

(() => {
    const params = new URLSearchParams(window.location.search);
    const input = document.getElementById('server');
    const server = params.get('server');
    if (server !== null) input.value = server;
    // After a failed attempt at a server, put the user back in the field to correct it.
    if (server !== null && params.get('error') !== null && params.get('waiting') === null) {
        input.focus();
        input.select();
    }

    const signInToServer = () => window.omniShell?.action('sign-in-server', input.value);

    document.getElementById('server-form').addEventListener('submit', (event) => {
        event.preventDefault();
        signInToServer();
    });

    document.getElementById('reopen').addEventListener('click', () => {
        if (params.get('waiting') === 'server') {
            signInToServer();
        } else {
            window.omniShell?.action('sign-in');
        }
    });
})();
