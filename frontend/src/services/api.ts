/**
 * Central API client.
 * Authentication headers and request retries will be added in Phase 2.
 */

const rawBaseUrl = import.meta.env.VITE_API_URL as string | undefined
const API_BASE_URL = (rawBaseUrl && rawBaseUrl.trim() ? rawBaseUrl.trim() : '/api/v1').replace(
  /\/+$/,
  '',
)

export const apiClient = {
  baseURL: API_BASE_URL,

  async get<T>(path: string): Promise<T> {
    const normalizedPath = path.startsWith('/') ? path : `/${path}`
    const response = await fetch(`${API_BASE_URL}${normalizedPath}`)
    if (!response.ok) {
      throw new Error(`API error: ${response.status}`)
    }
    return response.json() as Promise<T>
  },
}
