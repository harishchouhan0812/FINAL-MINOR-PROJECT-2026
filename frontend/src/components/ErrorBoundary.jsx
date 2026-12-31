import React from "react";

export default class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false, errorMessage: "" };
  }

  static getDerivedStateFromError(error) {
    return { hasError: true, errorMessage: error?.message || "Unexpected rendering error." };
  }

  componentDidCatch(error, errorInfo) {
    if (import.meta.env.DEV) {
      console.error("STUDENT OS ErrorBoundary caught:", error, errorInfo);
    }
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="flex min-h-screen items-center justify-center bg-canvas px-4">
          <div className="max-w-md rounded-2xl border border-line bg-surface p-8 text-center shadow-soft">
            <h1 className="font-display text-2xl font-bold text-ink">Something went wrong</h1>
            <p className="mt-2 text-sm text-muted">
              An unexpected error interrupted this view. Your saved academic data is safe.
            </p>
            {this.state.errorMessage && (
              <p className="mt-3 rounded-lg bg-canvas px-3 py-2 font-mono text-xs text-red-500">
                {this.state.errorMessage}
              </p>
            )}
            <div className="mt-6 flex justify-center gap-3">
              <button
                type="button"
                onClick={() => window.location.reload()}
                className="rounded-xl bg-teal-600 px-4 py-2 text-sm font-semibold text-white hover:bg-teal-500"
              >
                Reload Page
              </button>
              <a
                href="/"
                className="rounded-xl border border-line bg-canvas px-4 py-2 text-sm font-semibold text-ink hover:border-teal-500"
              >
                Go Home
              </a>
            </div>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}
