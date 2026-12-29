export function openList() {
    return fetch('/items', {method: 'GET'}).then(response => response.json());
}
