// Where the server is. Empty means "the same address as this page": Vite and nginx pass /api on to the services.
export const API_BASE = (import.meta.env?.VITE_API_BASE_URL ?? '').replace(/\/+$/, '');
