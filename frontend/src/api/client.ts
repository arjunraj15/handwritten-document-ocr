import axios, { AxiosError } from "axios";

export class ApiError extends Error {
  constructor(
    message: string,
    public status: number | null,
    public requestId?: string,
  ) {
    super(message);
  }
}

export const TOKEN_KEY = "access_token";

// Set by the store on startup, so the client can react to 401 without importing the store (circular).
let onUnauthorized: (() => void) | null = null;
export const setUnauthorizedHandler = (fn: () => void) => {
  onUnauthorized = fn;
};

export const api = axios.create({ baseURL: "/api/v1", timeout: 30_000 });

api.interceptors.request.use((config) => {
  config.headers.set("X-Request-ID", crypto.randomUUID());
  const token = localStorage.getItem(TOKEN_KEY);
  if (token) config.headers.set("Authorization", `Bearer ${token}`);
  return config;
});

api.interceptors.response.use(
  (response) => response,
  (error: AxiosError<{ detail?: unknown }>) => {
    const status = error.response?.status ?? null;
    if (status === 401) onUnauthorized?.();
    const detail = error.response?.data?.detail;
    const message =
      typeof detail === "string"
        ? detail
        : status
          ? `Request failed (${status})`
          : "Network error: backend unreachable";
    return Promise.reject(new ApiError(message, status, error.response?.headers?.["x-request-id"]));
  },
);
