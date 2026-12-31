import axios from "axios";

// In production (Vercel), use the backend URL from env variable.
// In development, use the Vite proxy ("/api" → localhost:8001).
const baseURL = import.meta.env.VITE_API_URL
  ? `${import.meta.env.VITE_API_URL}/api`
  : "/api";

const api = axios.create({
  baseURL,
  withCredentials: true,
});

api.interceptors.request.use((config) => {
  const token = localStorage.getItem("studentos_token");
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

let refreshPromise = null;

api.interceptors.response.use(
  (response) => response,
  async (error) => {
    const original = error.config;
    const status = error.response?.status;
    const url = original?.url || "";
    const isAuthRoute = url.includes("/auth/login") || url.includes("/auth/register") || url.includes("/auth/refresh");

    if (status === 401 && original && !original._retry && !isAuthRoute) {
      original._retry = true;
      try {
        if (!refreshPromise) {
          refreshPromise = axios
            .post(`${baseURL}/auth/refresh`, {}, { withCredentials: true })
            .then((res) => {
              if (res.data?.access_token) {
                localStorage.setItem("studentos_token", res.data.access_token);
              }
              return res.data;
            })
            .finally(() => {
              refreshPromise = null;
            });
        }
        const refreshed = await refreshPromise;
        if (refreshed?.access_token) {
          original.headers.Authorization = `Bearer ${refreshed.access_token}`;
        }
        return api(original);
      } catch {
        localStorage.removeItem("studentos_token");
        localStorage.removeItem("studentos_user");
        if (window.location.pathname.startsWith("/app")) {
          window.location.href = "/login";
        }
      }
    }
    return Promise.reject(error);
  }
);

export default api;
