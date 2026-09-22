export class ApiError extends Error {
  constructor(readonly details: string[]) {
    super(details.slice(0, 3).join(' '));
    this.name = 'ApiError';
  }
}

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = options.body instanceof FormData
    ? {}
    : { 'Content-Type': 'application/json', ...options.headers };
  const response = await fetch('/api' + path, { ...options, headers });

  if (!response.ok) {
    const body = await response.json().catch(() => ({ detail: 'Server could not complete this request.' }));
    const detail = body.detail;
    if (Array.isArray(detail)) {
      throw new ApiError(detail.map((x: unknown) => (typeof x === 'string' ? x : String(x))));
    }
    throw new ApiError([String(detail || response.statusText)]);
  }
  return response.json();
}
